"""RBAC-enforced, masked-only Python tools and per-agent permission matrix."""

import json
from collections import Counter
from datetime import UTC, datetime

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.approvals.models import ApprovalError, CreateApprovalRequest
from app.approvals.policy import parse_iso_utc
from app.approvals.service import ApprovalService
from app.copilot.models import ProposedActionSummary, VerifiedCallerContext
from app.copilot.privacy import wrap_document_for_prompt
from app.scoring.ring_graph import detect_rings, export_ring_graph
from app.search.hybrid import HybridSearchService
from app.search.models import SearchFilters
from app.security.leakage import assert_no_leaks
from app.store.models import CaseDetail, DocumentRecord
from app.store.repository import AccessDeniedError, OperationalRepository

AGENT_TOOL_ALLOWLIST: dict[str, frozenset[str]] = {
    "supervisor": frozenset({"list_dispute_deadlines"}),
    "fraud_triage": frozenset(
        {"get_case_overview", "get_transaction_scores", "search_evidence_and_policies"}
    ),
    "ring_investigation": frozenset(
        {"get_case_overview", "get_device_and_ring_graph", "find_similar_cases"}
    ),
    "dispute": frozenset(
        {
            "get_case_overview",
            "list_dispute_deadlines",
            "get_dispute_detail",
            "search_evidence_and_policies",
            "propose_privileged_action",
        }
    ),
    "merchant_risk": frozenset(
        {
            "get_merchant_risk_metrics",
            "search_evidence_and_policies",
            "propose_privileged_action",
        }
    ),
}

AGENT_ALLOWED_APPROVAL_ACTIONS: dict[str, frozenset[str]] = {
    "dispute": frozenset({"submit_representment", "accept_chargeback"}),
    "merchant_risk": frozenset({"hold_merchant_payout", "release_merchant_payout"}),
}


class _SearchInput(BaseModel):
    query: str = Field(min_length=1)
    doc_type: str | None = None
    case_id: str | None = None
    merchant_id: str | None = None
    reason_code: str | None = None
    limit: int = Field(default=6, ge=1, le=12)


class _ProposeActionInput(BaseModel):
    action_type: str
    case_id: str = ""
    dispute_id: str = ""
    merchant_id: str = ""
    target: str = ""
    reason: str
    expected_impact: str
    rollback_plan: str
    cited_evidence_ids: list[str] = Field(default_factory=list)


class CopilotToolSuite:
    """Server-bound, masked-only tool suite scoped to a single verified caller & turn."""

    def __init__(
        self,
        *,
        repo: OperationalRepository,
        search_service: HybridSearchService,
        approval_service: ApprovalService,
        caller: VerifiedCallerContext,
        default_case_id: str = "",
        default_dispute_id: str = "",
        default_merchant_id: str = "",
        explicit_action_intent: bool = False,
        session_id: str = "",
        run_id: str = "",
        forbidden_values: tuple[str, ...] = (),
        now_iso: str | None = None,
    ) -> None:
        self._repo = repo
        self._search_service = search_service
        self._approval_service = approval_service
        self._caller = caller
        self._default_case_id = default_case_id.strip()
        self._default_dispute_id = default_dispute_id.strip()
        self._default_merchant_id = default_merchant_id.strip()
        self._explicit_action_intent = explicit_action_intent
        self._session_id = session_id
        self._run_id = run_id
        self._forbidden_values = forbidden_values
        self._now_iso = now_iso

        self.retrieved_sources: dict[str, dict[str, str]] = {}
        self.proposed_actions: list[ProposedActionSummary] = []
        self.warnings: list[str] = []
        self.sensitive_context: bool = False
        self._cached_case: dict[str, CaseDetail | None] = {}

    def _register_source(
        self,
        source_id: str,
        *,
        source_type: str,
        title: str = "",
        detail: str = "",
    ) -> None:
        cleaned = source_id.strip()
        if not cleaned:
            return
        self.retrieved_sources[cleaned] = {
            "source_id": cleaned,
            "source_type": source_type,
            "title": title,
            "detail": detail,
        }

    def _record_warning(self, msg: str) -> None:
        if msg and msg not in self.warnings:
            self.warnings.append(msg)

    def _assert_safe_payload(self, data: object) -> None:
        serialized = json.dumps(data, sort_keys=True, default=str)
        assert_no_leaks([serialized], forbidden_values=self._forbidden_values)

    def _load_case(self, case_id: str) -> CaseDetail | None:
        cid = case_id.strip() or self._default_case_id
        if not cid:
            return None
        if cid not in self._cached_case:
            detail = self._repo.get_case_detail(
                cid,
                actor_role=self._caller.actor_role,
                actor_id=self._caller.actor_id,
            )
            self._cached_case[cid] = detail
            if detail is not None and detail.case.restricted:
                self.sensitive_context = True
        return self._cached_case[cid]

    def check_authoritative_fraud_confirmed(self, case_id: str = "") -> tuple[bool, list[str]]:
        """Derive fraud confirmation strictly from operational state (never LLM output)."""
        reasons: list[str] = []
        cid = case_id.strip() or self._default_case_id
        if not cid:
            return False, reasons
        detail = self._load_case(cid)
        if detail is None:
            return False, reasons
        if detail.case.status in {"confirmed_fraud", "fraud_confirmed"}:
            reasons.append(f"case_status:{detail.case.status}")
        approvals = self._repo.list_approvals(case_id=cid)
        for app in approvals:
            if app.fraud_signoff_by and app.status in {"approved", "executed", "verified"}:
                reasons.append(f"fraud_signoff:{app.action_id}")
        return bool(reasons), reasons

    def get_case_overview(self, case_id: str = "") -> dict[str, object]:
        """Return compact masked case overview without raw transaction dumps."""
        cid = case_id.strip() or self._default_case_id
        if not cid:
            return {"found": False, "error": "No case_id provided."}
        detail = self._load_case(cid)
        if detail is None:
            return {"found": False, "case_id": cid}

        self._register_source(
            detail.case.case_id,
            source_type="case",
            title=detail.case.title,
            detail=f"status={detail.case.status}, type={detail.case.case_type}",
        )
        if detail.case.ring_id:
            self._register_source(
                detail.case.ring_id,
                source_type="ring",
                title=f"Operational ring {detail.case.ring_id}",
                detail=detail.case.summary[:120],
            )
        for cb in detail.chargebacks:
            self._register_source(
                cb.dispute_id,
                source_type="chargeback",
                title=f"{cb.dispute_id} ({cb.reason_code})",
                detail=f"amount={cb.amount_inr} {cb.currency}, due_at={cb.due_at}",
            )
        for doc in detail.documents:
            if doc.restricted:
                self.sensitive_context = True
            self._register_source(
                doc.doc_id,
                source_type="policy" if doc.doc_type == "policy" else "document",
                title=doc.title or doc.doc_id,
                detail=f"doc_type={doc.doc_type}, untrusted={doc.untrusted_data}",
            )

        payload = {
            "found": True,
            "case_id": detail.case.case_id,
            "title": detail.case.title,
            "case_type": detail.case.case_type,
            "ring_id": detail.case.ring_id,
            "status": detail.case.status,
            "risk_score": detail.case.risk_score,
            "restricted": detail.case.restricted,
            "summary": detail.case.summary,
            "transaction_count": len(detail.transactions),
            "dispute_ids": [cb.dispute_id for cb in detail.chargebacks],
            "merchant_ids": sorted({t.merchant_id for t in detail.transactions if t.merchant_id}),
            "visible_doc_ids": [d.doc_id for d in detail.documents],
            "wrapped_case_documents": [
                {
                    "doc_id": d.doc_id,
                    "doc_type": d.doc_type,
                    "restricted": d.restricted,
                    "untrusted_data": d.untrusted_data,
                    "wrapped_content": wrap_document_for_prompt(d)[0],
                }
                for d in detail.documents
            ],
        }
        self._assert_safe_payload(payload)
        return payload

    def get_transaction_scores(self, case_id: str = "") -> dict[str, object]:
        """Return deterministic rule/score summaries for case transactions (masked)."""
        cid = case_id.strip() or self._default_case_id
        detail = self._load_case(cid)
        txns = detail.transactions if detail is not None else []
        if not txns and self._default_dispute_id:
            cb = self._repo.get_chargeback(self._default_dispute_id)
            if cb is not None:
                txn = self._repo.get_transaction(cb.txn_id)
                if txn is not None:
                    txns = [txn]
        if not txns and self._default_merchant_id:
            txns = self._repo.list_transactions(merchant_id=self._default_merchant_id)[:10]

        auth_confirmed, auth_reasons = self.check_authoritative_fraud_confirmed(cid)
        ring_links = self._repo.get_operational_ring_links(case_id=cid) if cid else []
        reason_counter: Counter[str] = Counter()
        txn_summaries: list[dict[str, object]] = []
        max_score: float | None = None

        for txn in txns[:12]:
            hist = self._repo.get_current_score_history(txn.txn_id)
            score = hist.fraud_score if hist is not None else txn.fraud_score
            rule_score = hist.rule_score if hist is not None else txn.fraud_score
            codes = hist.reason_codes if hist is not None else txn.reason_codes
            if score is not None:
                max_score = score if max_score is None else max(max_score, score)
            for code in codes:
                reason_counter[code] += 1
            self._register_source(
                txn.txn_id,
                source_type="transaction",
                title=f"{txn.txn_id} ({txn.payment_method}, {txn.amount_inr} {txn.currency})",
                detail=f"fraud_score={score}, codes={','.join(codes)}",
            )
            txn_summaries.append(
                {
                    "txn_id": txn.txn_id,
                    "timestamp_utc": txn.timestamp_utc,
                    "amount_inr": txn.amount_inr,
                    "payment_method": txn.payment_method,
                    "merchant_id": txn.merchant_id,
                    "bin": txn.bin,
                    "last4": txn.last4,
                    "device_id": txn.device_id,
                    "subnet_token": txn.subnet_token,
                    "fraud_score": score,
                    "rule_score": rule_score,
                    "reason_codes": codes,
                }
            )

        payload = {
            "case_id": cid,
            "authoritative_confirmed": auth_confirmed,
            "authoritative_reasons": auth_reasons,
            "operational_ring_ids": [r.ring_id for r in ring_links],
            "transaction_count": len(txns),
            "max_fraud_score": max_score,
            "reason_code_counts": dict(reason_counter),
            "transactions": txn_summaries,
        }
        self._assert_safe_payload(payload)
        return payload

    def get_device_and_ring_graph(self, case_id: str = "") -> dict[str, object]:
        """Return token-optimised entity-relationship graph and ring hubs."""
        cid = case_id.strip() or self._default_case_id
        detail = self._load_case(cid)
        if detail is None:
            return {"found": False, "case_id": cid}

        all_txns = self._repo.list_transactions()
        all_logs = self._repo.list_device_logs()
        all_cbs = self._repo.list_chargebacks()
        rings = detect_rings(all_txns, chargebacks=all_cbs)
        for idx, ring in enumerate(rings):
            if detail.case.ring_id and ring.ring_id == detail.case.ring_id:
                rings[idx] = ring.model_copy(update={"case_id": detail.case.case_id})
        graph = export_ring_graph(
            all_txns,
            all_logs,
            all_cbs,
            rings,
            case_id=detail.case.case_id,
        )

        nodes = graph.nodes or []
        edges = graph.edges or []
        entity_summary = [
            {
                "entity_type": e.entity_type,
                "entity_id": e.entity_id,
                "label": e.label,
                "risk_flag": e.risk_flag,
            }
            for e in detail.entities[:25]
        ]
        rel_summary = [
            f"{r.src_type}:{r.src_id} -[{r.relation}]-> {r.dst_type}:{r.dst_id}"
            for r in detail.relationships[:30]
        ]
        ring_reg = self._repo.get_operational_ring_links(case_id=detail.case.case_id)
        shared_hubs = sorted({hub for rec in ring_reg for hub in rec.shared_hubs})
        login_only_devices = sorted(
            {
                log.device_id
                for log in all_logs
                if log.event == "login"
                and log.customer_id in {e.entity_id for e in detail.entities if e.entity_type == "customer"}
                and not any(t.device_id == log.device_id for t in detail.transactions)
            }
        )

        self._register_source(
            detail.case.case_id,
            source_type="case",
            title=detail.case.title,
            detail="Entity graph",
        )
        if detail.case.ring_id:
            self._register_source(
                detail.case.ring_id,
                source_type="ring",
                title=f"Ring {detail.case.ring_id}",
                detail=f"hubs={','.join(shared_hubs)}",
            )

        payload = {
            "found": True,
            "case_id": detail.case.case_id,
            "ring_id": detail.case.ring_id,
            "shared_hubs": shared_hubs,
            "node_count": len(nodes) if nodes else len(detail.entities),
            "edge_count": len(edges) if edges else len(detail.relationships),
            "entities": entity_summary,
            "relationships": rel_summary,
            "login_only_contrast_devices": login_only_devices,
            "linked_merchants": sorted(
                {e.entity_id for e in detail.entities if e.entity_type == "merchant"}
            ),
            "linked_customers": sorted(
                {e.entity_id for e in detail.entities if e.entity_type == "customer"}
            ),
        }
        self._assert_safe_payload(payload)
        return payload

    def find_similar_cases(self, case_id: str = "") -> dict[str, object]:
        """Return RBAC-filtered similar cases (never surfaces restricted cases to unentitled roles)."""
        cid = case_id.strip() or self._default_case_id
        if not cid:
            return {"case_id": "", "similar_cases": []}
        similar = self._repo.list_similar_cases(
            cid,
            actor_role=self._caller.actor_role,
            limit=5,
        )
        items: list[dict[str, object]] = []
        for rec in similar:
            if rec.restricted:
                self.sensitive_context = True
            self._register_source(
                rec.case_id,
                source_type="case",
                title=rec.title,
                detail=f"status={rec.status}",
            )
            items.append(
                {
                    "case_id": rec.case_id,
                    "title": rec.title,
                    "case_type": rec.case_type,
                    "status": rec.status,
                    "risk_score": rec.risk_score,
                }
            )
        payload = {"case_id": cid, "similar_cases": items}
        self._assert_safe_payload(payload)
        return payload

    def list_dispute_deadlines(self, *, status: str = "open") -> dict[str, object]:
        """Return disputes ordered by soonest due_at deadline."""
        cbs = self._repo.list_chargebacks(status=status or None)
        now_dt = parse_iso_utc(self._now_iso) if self._now_iso else datetime.now(UTC)
        rows: list[dict[str, object]] = []
        for cb in sorted(cbs, key=lambda item: item.due_at):
            hours_remaining: float | None = None
            try:
                due_dt = parse_iso_utc(cb.due_at)
                hours_remaining = round((due_dt - now_dt).total_seconds() / 3600.0, 2)
            except ValueError:
                hours_remaining = None
            self._register_source(
                cb.dispute_id,
                source_type="chargeback",
                title=f"{cb.dispute_id} ({cb.reason_code})",
                detail=f"due_at={cb.due_at}, amount={cb.amount_inr} {cb.currency}",
            )
            rows.append(
                {
                    "dispute_id": cb.dispute_id,
                    "txn_id": cb.txn_id,
                    "reason_code": cb.reason_code,
                    "amount_inr": cb.amount_inr,
                    "currency": cb.currency,
                    "due_at": cb.due_at,
                    "hours_remaining": hours_remaining,
                    "within_48h": hours_remaining is not None and hours_remaining <= 48.0,
                    "status": cb.status,
                }
            )
        payload = {"count": len(rows), "disputes": rows}
        self._assert_safe_payload(payload)
        return payload

    def get_dispute_detail(self, dispute_id: str = "") -> dict[str, object]:
        """Return chargeback metadata, POL-07 verification status, and linked ring flags."""
        did = dispute_id.strip() or self._default_dispute_id
        if not did and self._default_case_id:
            detail = self._load_case(self._default_case_id)
            if detail and detail.chargebacks:
                did = detail.chargebacks[0].dispute_id
        if not did:
            return {"found": False, "error": "No dispute_id provided."}

        cb = self._repo.get_chargeback(did)
        if cb is None:
            return {"found": False, "dispute_id": did}

        self._register_source(
            cb.dispute_id,
            source_type="chargeback",
            title=f"{cb.dispute_id} ({cb.reason_code})",
            detail=f"amount={cb.amount_inr} {cb.currency}, due_at={cb.due_at}",
        )
        txn = self._repo.get_transaction(cb.txn_id)
        ring_links = self._repo.get_operational_ring_links(
            txn_id=cb.txn_id,
            case_id=self._default_case_id,
        )
        approvals = self._repo.list_approvals(case_id=self._default_case_id or None)
        dispute_approvals = [a for a in approvals if a.dispute_id == cb.dispute_id]

        payload = {
            "found": True,
            "dispute_id": cb.dispute_id,
            "txn_id": cb.txn_id,
            "merchant_id": txn.merchant_id if txn else "",
            "network": cb.network,
            "bin": cb.bin,
            "last4": cb.last4,
            "reason_code": cb.reason_code,
            "reason_desc": cb.reason_desc,
            "amount_inr": cb.amount_inr,
            "currency": cb.currency,
            "received_at": cb.received_at,
            "due_at": cb.due_at,
            "status": cb.status,
            "evidence_refs": cb.evidence_refs,
            "operational_ring_linked": bool(ring_links),
            "requires_second_approver": cb.amount_inr > 20000.0,
            "existing_approvals": [
                {
                    "approval_id": a.approval_id,
                    "action_type": a.action_type,
                    "status": a.status,
                    "approval_stage": a.approval_stage,
                }
                for a in dispute_approvals
            ],
        }
        self._assert_safe_payload(payload)
        return payload

    def search_evidence_and_policies(
        self,
        query: str,
        *,
        doc_type: str | None = None,
        case_id: str | None = None,
        merchant_id: str | None = None,
        reason_code: str | None = None,
        limit: int = 6,
    ) -> dict[str, object]:
        """Run RBAC-enforced hybrid search and wrap untrusted documents as data only."""
        filters = SearchFilters(
            doc_type=doc_type,
            case_id=case_id,
            merchant_id=merchant_id,
            reason_code=reason_code,
        )
        resp = self._search_service.search(
            query,
            actor_role=self._caller.actor_role,
            actor_id=self._caller.actor_id,
            filters=filters,
            limit=limit,
        )
        if resp.warning:
            self._record_warning(resp.warning)

        hits_out: list[dict[str, object]] = []
        for hit in resp.hits:
            if hit.restricted:
                self.sensitive_context = True
            doc = DocumentRecord(
                doc_id=hit.doc_id,
                doc_type=hit.doc_type,  # type: ignore[arg-type]
                title=hit.title,
                source_path="",
                extraction_method="text",
                text=hit.text,
                merchant_id=hit.merchant_id,
                reason_code=hit.reason_code,
                payment_method=hit.payment_method,
                doc_date=hit.doc_date,
                case_id=hit.case_id,
                untrusted_data=hit.untrusted_data,
                restricted=hit.restricted,
            )
            wrapped_text, injection_flag = wrap_document_for_prompt(doc)
            if injection_flag:
                self._record_warning(
                    f"Prompt-injection phrasing detected in untrusted document {hit.doc_id}; isolated as data."
                )
                self._repo.append_audit_log(
                    actor_id=self._caller.actor_id,
                    actor_role=self._caller.actor_role,
                    event_type="PROMPT_INJECTION_ISOLATED",
                    severity="MEDIUM",
                    source="copilot.tools.search",
                    target_id=hit.doc_id,
                    detail=f"Isolated untrusted document '{hit.doc_id}' containing override phrasing.",
                )
            self._register_source(
                hit.doc_id,
                source_type="policy" if hit.doc_type == "policy" else "document",
                title=hit.title or hit.doc_id,
                detail=f"doc_type={hit.doc_type}, rrf={hit.rrf_score}",
            )
            hits_out.append(
                {
                    "doc_id": hit.doc_id,
                    "doc_type": hit.doc_type,
                    "title": hit.title,
                    "untrusted_data": hit.untrusted_data,
                    "restricted": hit.restricted,
                    "wrapped_content": wrapped_text,
                }
            )

        payload = {
            "mode": resp.mode,
            "fallback_used": resp.fallback_used,
            "warning": resp.warning,
            "hits": hits_out,
        }
        self._assert_safe_payload(payload)
        return payload

    def get_merchant_risk_metrics(self, merchant_id: str = "") -> dict[str, object]:
        """Return merchant profile and aggregated transaction/chargeback risk metrics."""
        mid = merchant_id.strip() or self._default_merchant_id
        if not mid and self._default_case_id:
            detail = self._load_case(self._default_case_id)
            if detail and detail.transactions:
                mid = detail.transactions[0].merchant_id
        if not mid:
            return {"found": False, "error": "No merchant_id provided."}

        profile = self._repo.get_merchant_profile(mid)
        if profile is None:
            return {"found": False, "merchant_id": mid}

        txns = self._repo.list_transactions(merchant_id=mid)
        txn_ids = {t.txn_id for t in txns}
        cbs = [cb for cb in self._repo.list_chargebacks() if cb.txn_id in txn_ids]
        reason_counts: Counter[str] = Counter()
        high_risk_txns = 0
        for txn in txns:
            hist = self._repo.get_current_score_history(txn.txn_id)
            score = hist.fraud_score if hist is not None else txn.fraud_score
            codes = hist.reason_codes if hist is not None else txn.reason_codes
            if score is not None and score >= 70.0:
                high_risk_txns += 1
            for code in codes:
                reason_counts[code] += 1

        self._register_source(
            profile.merchant_id,
            source_type="merchant",
            title=profile.display_name,
            detail=f"risk_tier={profile.risk_tier}, cb_rate={profile.chargeback_rate_pct}%",
        )
        for cb in cbs:
            self._register_source(
                cb.dispute_id,
                source_type="chargeback",
                title=f"{cb.dispute_id} ({cb.reason_code})",
                detail=f"amount={cb.amount_inr} {cb.currency}",
            )

        payload = {
            "found": True,
            "merchant_id": profile.merchant_id,
            "display_name": profile.display_name,
            "category": profile.category,
            "risk_tier": profile.risk_tier,
            "chargeback_rate_pct": profile.chargeback_rate_pct,
            "payout_hold_active": profile.payout_hold_active,
            "notes": profile.notes,
            "transaction_count": len(txns),
            "high_risk_transaction_count": high_risk_txns,
            "chargeback_count": len(cbs),
            "reason_code_counts": dict(reason_counts),
        }
        self._assert_safe_payload(payload)
        return payload

    def propose_privileged_action(
        self,
        *,
        agent_name: str,
        action_type: str,
        reason: str,
        expected_impact: str,
        rollback_plan: str,
        case_id: str = "",
        dispute_id: str = "",
        merchant_id: str = "",
        target: str = "",
        cited_evidence_ids: list[str] | None = None,
    ) -> dict[str, object]:
        """Propose an approval-gated action via ApprovalService using server caller identity."""
        allowed_actions = AGENT_ALLOWED_APPROVAL_ACTIONS.get(agent_name, frozenset())
        if action_type not in allowed_actions:
            self._repo.append_audit_log(
                actor_id=self._caller.actor_id,
                actor_role=self._caller.actor_role,
                event_type="ACCESS_DENIED",
                severity="MEDIUM",
                source=f"copilot.tools.{agent_name}",
                target_id=action_type,
                detail=f"Agent '{agent_name}' is not allowed to propose '{action_type}'.",
            )
            return {"proposed": False, "error": f"Agent '{agent_name}' cannot propose '{action_type}'."}

        if not self._explicit_action_intent:
            return {
                "proposed": False,
                "error": "Privileged action was not explicitly requested by the analyst.",
            }

        eff_case_id = case_id.strip() or self._default_case_id
        eff_dispute_id = dispute_id.strip() or self._default_dispute_id
        eff_merchant_id = merchant_id.strip() or self._default_merchant_id
        eff_target = target.strip() or eff_dispute_id or eff_merchant_id or eff_case_id

        req = CreateApprovalRequest(
            action_type=action_type,  # type: ignore[arg-type]
            actor_id=self._caller.actor_id,
            actor_role=self._caller.actor_role,
            case_id=eff_case_id,
            dispute_id=eff_dispute_id,
            merchant_id=eff_merchant_id,
            target=eff_target,
            reason=reason,
            expected_impact=expected_impact,
            rollback_plan=rollback_plan,
            cited_evidence_ids=list(cited_evidence_ids or []),
            idempotency_key=f"copilot:{self._run_id}:{action_type}:{eff_target}",
        )
        try:
            record = self._approval_service.request_action(req, now_iso=self._now_iso)
        except (ApprovalError, AccessDeniedError) as exc:
            return {"proposed": False, "error": str(exc)}

        summary = ProposedActionSummary(
            approval_id=record.approval_id,
            action_id=record.action_id,
            action_type=record.action_type,
            target=record.target,
            status=record.status,
            approval_stage=record.approval_stage,
            requires_fraud_signoff=record.requires_fraud_signoff,
            requires_second_approver=record.requires_second_approver,
            reason=record.reason,
        )
        self.proposed_actions.append(summary)
        return {"proposed": True, "approval": summary.model_dump(mode="json")}

    def execute_tool(
        self,
        agent_name: str,
        tool_name: str,
        args: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Execute a tool strictly if permitted for agent_name."""
        allowed = AGENT_TOOL_ALLOWLIST.get(agent_name, frozenset())
        if tool_name not in allowed:
            self._repo.append_audit_log(
                actor_id=self._caller.actor_id,
                actor_role=self._caller.actor_role,
                event_type="ACCESS_DENIED",
                severity="MEDIUM",
                source=f"copilot.tools.{agent_name}",
                target_id=tool_name,
                detail=f"Agent '{agent_name}' denied access to tool '{tool_name}'.",
            )
            return {"error": f"Tool '{tool_name}' is not permitted for agent '{agent_name}'."}

        params = dict(args or {})
        if tool_name == "get_case_overview":
            return self.get_case_overview(str(params.get("case_id", "")))
        if tool_name == "get_transaction_scores":
            return self.get_transaction_scores(str(params.get("case_id", "")))
        if tool_name == "get_device_and_ring_graph":
            return self.get_device_and_ring_graph(str(params.get("case_id", "")))
        if tool_name == "find_similar_cases":
            return self.find_similar_cases(str(params.get("case_id", "")))
        if tool_name == "list_dispute_deadlines":
            return self.list_dispute_deadlines(status=str(params.get("status", "open")))
        if tool_name == "get_dispute_detail":
            return self.get_dispute_detail(str(params.get("dispute_id", "")))
        if tool_name == "search_evidence_and_policies":
            return self.search_evidence_and_policies(
                str(params.get("query", "")),
                doc_type=str(params["doc_type"]) if params.get("doc_type") else None,
                case_id=str(params["case_id"]) if params.get("case_id") else None,
                merchant_id=str(params["merchant_id"]) if params.get("merchant_id") else None,
                reason_code=str(params["reason_code"]) if params.get("reason_code") else None,
                limit=int(params.get("limit", 6)),  # type: ignore[arg-type]
            )
        if tool_name == "get_merchant_risk_metrics":
            return self.get_merchant_risk_metrics(str(params.get("merchant_id", "")))
        if tool_name == "propose_privileged_action":
            return self.propose_privileged_action(
                agent_name=agent_name,
                action_type=str(params.get("action_type", "")),
                reason=str(params.get("reason", "")),
                expected_impact=str(params.get("expected_impact", "")),
                rollback_plan=str(params.get("rollback_plan", "")),
                case_id=str(params.get("case_id", "")),
                dispute_id=str(params.get("dispute_id", "")),
                merchant_id=str(params.get("merchant_id", "")),
                target=str(params.get("target", "")),
                cited_evidence_ids=list(params.get("cited_evidence_ids") or []),  # type: ignore[arg-type]
            )
        return {"error": f"Unknown tool '{tool_name}'."}

    def get_langchain_tools(self, agent_name: str) -> list[StructuredTool]:
        """Build LangChain StructuredTools bound strictly to agent_name's allow-list."""
        allowed = AGENT_TOOL_ALLOWLIST.get(agent_name, frozenset())
        lc_tools: list[StructuredTool] = []

        if "search_evidence_and_policies" in allowed:
            lc_tools.append(
                StructuredTool.from_function(
                    func=lambda query, doc_type=None, case_id=None, merchant_id=None, reason_code=None, limit=6: self.search_evidence_and_policies(
                        query,
                        doc_type=doc_type,
                        case_id=case_id,
                        merchant_id=merchant_id,
                        reason_code=reason_code,
                        limit=limit,
                    ),
                    name="search_evidence_and_policies",
                    description="Search masked evidence, complaints, and policies with metadata filters.",
                    args_schema=_SearchInput,
                )
            )

        if "propose_privileged_action" in allowed:
            lc_tools.append(
                StructuredTool.from_function(
                    func=lambda action_type, reason, expected_impact, rollback_plan, case_id="", dispute_id="", merchant_id="", target="", cited_evidence_ids=None: self.propose_privileged_action(
                        agent_name=agent_name,
                        action_type=action_type,
                        reason=reason,
                        expected_impact=expected_impact,
                        rollback_plan=rollback_plan,
                        case_id=case_id,
                        dispute_id=dispute_id,
                        merchant_id=merchant_id,
                        target=target,
                        cited_evidence_ids=cited_evidence_ids,
                    ),
                    name="propose_privileged_action",
                    description="Propose a privileged action (e.g. hold_merchant_payout, accept_chargeback, submit_representment) in the approval queue.",
                    args_schema=_ProposeActionInput,
                )
            )

        return lc_tools
