"""Privileged action approval workflow, simulator execution, verification, reversal, and unmask."""

import json
import uuid
from decimal import Decimal

from app.approvals.executor import (
    execute_action_simulator,
    reverse_action_simulator,
    verify_action_simulator,
)
from app.approvals.models import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalPermissionError,
    ApprovalPolicyError,
    ApproveActionRequest,
    CreateApprovalRequest,
    ExecuteApprovalRequest,
    FraudSignoffRequest,
    RejectApprovalRequest,
    ReverseActionRequest,
    SelfApprovalError,
    UnmaskTokenRequest,
    UnmaskTokenResponse,
    VerifyActionRequest,
)
from app.approvals.policy import (
    ACTION_APPROVER_ROLES,
    ACTION_EXECUTOR_ROLES,
    FRAUD_SIGNOFF_ROLES,
    REQUEST_ALLOWED_ROLES,
    evaluate_action_policy,
    recheck_approval_policy,
)
from app.security.leakage import assert_no_leaks
from app.security.vault import ENTITLED_UNMASK_ROLES, TokenVault
from app.store.models import ApprovalRecord
from app.store.repository import ConcurrentTransitionError, OperationalRepository, utc_now_iso

_REJECTABLE_STATUSES = frozenset({"proposed", "approved"})
_REVERSIBLE_STATUSES = frozenset({"executed", "verified"})


def _normalize_role(role: str) -> str:
    return role.strip().lower()


def _resolve_requested_amount(req: CreateApprovalRequest) -> Decimal | None:
    if req.amount is not None and req.amount_inr is not None:
        a = Decimal(str(req.amount)).quantize(Decimal("0.01"))
        b = Decimal(str(req.amount_inr)).quantize(Decimal("0.01"))
        if a != b:
            raise ApprovalPolicyError(
                f"Conflicting amount ({a}) and amount_inr ({b}) provided."
            )
        return a
    if req.amount is not None:
        return Decimal(str(req.amount)).quantize(Decimal("0.01"))
    if req.amount_inr is not None:
        return Decimal(str(req.amount_inr)).quantize(Decimal("0.01"))
    return None


def _resolve_target(req: CreateApprovalRequest) -> str:
    if req.target.strip():
        return req.target.strip()
    if req.dispute_id.strip():
        return req.dispute_id.strip()
    if req.merchant_id.strip():
        return req.merchant_id.strip()
    return req.case_id.strip()


def _build_canonical_payload(
    req: CreateApprovalRequest,
    *,
    cited_evidence_ids: list[str],
    ring_case_ids: list[str],
    ring_signals: list[str],
) -> dict[str, object]:
    payload: dict[str, object] = dict(req.payload)
    if req.merchant_id.strip():
        payload["merchant_id"] = req.merchant_id.strip()
    if req.reason.strip():
        payload["reason"] = req.reason.strip()
    payload["cited_evidence_ids"] = list(cited_evidence_ids)
    if req.evidence_verification is not None:
        payload["evidence_verification"] = req.evidence_verification.model_dump()
    if ring_case_ids:
        payload["ring_case_ids"] = list(ring_case_ids)
    if ring_signals:
        payload["ring_signals"] = list(ring_signals)
    return payload


def _idempotency_fingerprint(
    *,
    action_type: str,
    case_id: str,
    dispute_id: str,
    target: str,
    amount: Decimal,
    currency: str,
    merchant_id: str,
    cited_evidence_ids: list[str],
    evidence_verification: dict[str, object] | None,
    reason: str,
    expected_impact: str,
    rollback_plan: str,
    user_payload: dict[str, object],
) -> dict[str, object]:
    return {
        "action_type": action_type,
        "case_id": case_id.strip(),
        "dispute_id": dispute_id.strip(),
        "target": target.strip(),
        "amount": str(amount.quantize(Decimal("0.01"))),
        "currency": currency.strip().upper(),
        "merchant_id": merchant_id.strip(),
        "cited_evidence_ids": sorted({item.strip() for item in cited_evidence_ids if item.strip()}),
        "evidence_verification": evidence_verification,
        "reason": reason.strip(),
        "expected_impact": expected_impact.strip(),
        "rollback_plan": rollback_plan.strip(),
        "user_payload": user_payload,
    }


class ApprovalService:
    """Enforces PDF privileged-action audit lifecycle, POL-07 gates, and TokenVault unmasking."""

    def __init__(
        self,
        repo: OperationalRepository,
        *,
        vault: TokenVault | None = None,
    ) -> None:
        self._repo = repo
        self._vault = vault

    def _deny_access(
        self,
        *,
        actor_id: str,
        actor_role: str,
        source: str,
        target_id: str,
        detail: str,
    ) -> ApprovalPermissionError:
        self._repo.append_audit_log(
            actor_id=actor_id or "unknown",
            actor_role=actor_role or "unknown",
            event_type="ACCESS_DENIED",
            severity="MEDIUM",
            source=source,
            target_id=target_id,
            detail=detail,
        )
        return ApprovalPermissionError(detail)

    def _reject_stale_in_tx(
        self,
        record: ApprovalRecord,
        *,
        violations: list[str],
        now: str,
    ) -> None:
        reason = "; ".join(violations)
        rejected = record.model_copy(
            update={
                "status": "rejected",
                "approval_stage": "rejected",
                "rejected_by": "system",
                "rejected_role": "system",
                "rejected_at": now,
                "rejection_reason": reason,
                "updated_at": now,
            }
        )
        self._repo.update_approval(
            rejected,
            expected_status=record.status,
            expected_stage=record.approval_stage,
            commit=False,
        )
        self._repo.append_audit_log(
            actor_id="system",
            actor_role="system",
            event_type="APPROVAL_REJECTED",
            severity="MEDIUM",
            source="approvals.policy_recheck",
            target_id=record.action_id,
            detail=f"Rejected stale approval '{record.action_id}': {reason}",
            metadata={
                "action_id": record.action_id,
                "action_type": record.action_type,
                "target": record.target,
                "dispute_id": record.dispute_id,
            },
            commit=False,
        )

    def request_action(
        self,
        req: CreateApprovalRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Propose a gated privileged action or return an idempotent match."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        if role not in REQUEST_ALLOWED_ROLES:
            raise self._deny_access(
                actor_id=actor_id,
                actor_role=role,
                source="approvals.request_action",
                target_id=req.dispute_id or req.case_id or req.merchant_id or req.action_type,
                detail=f"Role '{role}' is not authorized to propose privileged actions.",
            )

        if not req.reason.strip():
            raise ApprovalPolicyError("Proposal must include a non-empty reason.")
        if not req.expected_impact.strip():
            raise ApprovalPolicyError(
                "Proposal must include expected_impact (customer or merchant impact)."
            )
        if not req.rollback_plan.strip():
            raise ApprovalPolicyError("Proposal must include a rollback_plan.")

        requested_amount = _resolve_requested_amount(req)

        leak_inputs = [
            req.reason,
            req.expected_impact,
            req.rollback_plan,
            req.target,
            json.dumps(req.payload, sort_keys=True),
        ]
        if req.evidence_verification is not None and req.evidence_verification.notes:
            leak_inputs.append(req.evidence_verification.notes)
        if req.idempotency_key:
            leak_inputs.append(req.idempotency_key)
        assert_no_leaks(leak_inputs)

        now = now_iso or utc_now_iso()
        target = _resolve_target(req)
        policy_failure_detail: str | None = None
        not_found_detail: str | None = None

        with self._repo.transaction(immediate=True):
            # Resolve authoritative amount for dispute actions so callers cannot spoof below 20k INR.
            effective_amount = requested_amount if requested_amount is not None else Decimal("0.00")
            if req.action_type in {"submit_representment", "accept_chargeback"}:
                cb = (
                    self._repo.get_chargeback(req.dispute_id.strip())
                    if req.dispute_id.strip()
                    else None
                )
                if cb is None:
                    not_found_detail = f"Chargeback '{req.dispute_id}' not found."
                else:
                    cb_amount = Decimal(str(cb.amount_inr)).quantize(Decimal("0.01"))
                    if requested_amount is not None and requested_amount != cb_amount:
                        policy_failure_detail = (
                            f"Requested amount {requested_amount} does not match authoritative "
                            f"chargeback amount {cb_amount}."
                        )
                    effective_amount = cb_amount

            if not_found_detail is None and req.idempotency_key:
                existing = self._repo.get_approval_by_idempotency_key(req.idempotency_key)
                if existing is not None:
                    existing_user_payload = {
                        k: v
                        for k, v in existing.payload.items()
                        if k
                        not in {
                            "merchant_id",
                            "reason",
                            "cited_evidence_ids",
                            "evidence_verification",
                            "ring_case_ids",
                            "ring_signals",
                        }
                    }
                    existing_ev = existing.payload.get("evidence_verification")
                    existing_fp = _idempotency_fingerprint(
                        action_type=existing.action_type,
                        case_id=existing.case_id,
                        dispute_id=existing.dispute_id,
                        target=existing.target,
                        amount=existing.amount,
                        currency=existing.currency,
                        merchant_id=str(existing.payload.get("merchant_id", "")),
                        cited_evidence_ids=list(existing.payload.get("cited_evidence_ids", []))  # type: ignore[arg-type]
                        if isinstance(existing.payload.get("cited_evidence_ids"), list)
                        else [],
                        evidence_verification=dict(existing_ev)
                        if isinstance(existing_ev, dict)
                        else None,
                        reason=existing.reason,
                        expected_impact=existing.expected_impact,
                        rollback_plan=existing.rollback_plan,
                        user_payload=existing_user_payload,
                    )
                    req_fp = _idempotency_fingerprint(
                        action_type=req.action_type,
                        case_id=req.case_id,
                        dispute_id=req.dispute_id,
                        target=target,
                        amount=effective_amount,
                        currency=req.currency,
                        merchant_id=req.merchant_id,
                        cited_evidence_ids=req.cited_evidence_ids,
                        evidence_verification=req.evidence_verification.model_dump()
                        if req.evidence_verification is not None
                        else None,
                        reason=req.reason,
                        expected_impact=req.expected_impact,
                        rollback_plan=req.rollback_plan,
                        user_payload=req.payload,
                    )
                    if existing_fp != req_fp:
                        raise ApprovalConflictError(
                            f"Idempotency key '{req.idempotency_key}' already used with a "
                            "different payload."
                        )
                    return existing

            if not_found_detail is None and policy_failure_detail is None:
                evaluation = evaluate_action_policy(
                    self._repo,
                    action_type=req.action_type,
                    case_id=req.case_id,
                    dispute_id=req.dispute_id,
                    merchant_id=req.merchant_id,
                    amount=effective_amount,
                    cited_evidence_ids=req.cited_evidence_ids,
                    evidence_verification=req.evidence_verification,
                    now_iso=now,
                )
                if evaluation.violations:
                    policy_failure_detail = "; ".join(evaluation.violations)
                else:
                    action_uuid = str(uuid.uuid4())
                    evidence_summary = ", ".join(evaluation.cited_evidence_ids)
                    payload = _build_canonical_payload(
                        req,
                        cited_evidence_ids=evaluation.cited_evidence_ids,
                        ring_case_ids=evaluation.ring_case_ids,
                        ring_signals=evaluation.ring_signals,
                    )
                    record = ApprovalRecord(
                        approval_id=action_uuid,
                        action_id=action_uuid,
                        case_id=req.case_id.strip(),
                        dispute_id=req.dispute_id.strip(),
                        target=target,
                        action_type=req.action_type,
                        amount=effective_amount,
                        amount_inr=float(effective_amount),
                        currency=req.currency.strip().upper(),
                        reason=req.reason.strip(),
                        evidence=evidence_summary,
                        expected_impact=req.expected_impact.strip(),
                        rollback_plan=req.rollback_plan.strip(),
                        payload=payload,
                        status=evaluation.initial_status,
                        approval_stage=evaluation.initial_stage,
                        requires_fraud_signoff=evaluation.requires_fraud_signoff,
                        requires_second_approver=evaluation.requires_second_approver,
                        requested_by=actor_id,
                        requested_role=role,
                        requested_at=now,
                        idempotency_key=req.idempotency_key,
                        created_at=now,
                        updated_at=now,
                    )
                    self._repo.create_approval(record, commit=False)
                    self._repo.append_audit_log(
                        actor_id=actor_id,
                        actor_role=role,
                        event_type="ACTION_PROPOSED",
                        severity="INFO",
                        source="approvals.request_action",
                        target_id=record.action_id,
                        detail=(
                            f"Proposed {record.action_type} on {record.target} "
                            f"(status={record.status}, stage={record.approval_stage}, "
                            f"fraud_signoff={record.requires_fraud_signoff}, "
                            f"second_approver={record.requires_second_approver})."
                        ),
                        metadata={
                            "action_id": record.action_id,
                            "action_type": record.action_type,
                            "target": record.target,
                            "amount": str(record.amount),
                            "currency": record.currency,
                            "case_id": record.case_id,
                            "dispute_id": record.dispute_id,
                            "reason": record.reason,
                            "evidence": record.evidence,
                            "expected_impact": record.expected_impact,
                            "rollback_plan": record.rollback_plan,
                        },
                        commit=False,
                    )
                    return record

        if not_found_detail is not None:
            raise ApprovalNotFoundError(not_found_detail)

        assert policy_failure_detail is not None
        self._repo.append_audit_log(
            actor_id=actor_id,
            actor_role=role,
            event_type="APPROVAL_POLICY_REJECTED",
            severity="MEDIUM",
            source="approvals.request_action",
            target_id=target or req.action_type,
            detail=f"Blocked {req.action_type} proposal: {policy_failure_detail}",
        )
        raise ApprovalPolicyError(policy_failure_detail)

    def grant_fraud_signoff(
        self,
        action_id: str,
        req: FraudSignoffRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Grant fraud_lead sign-off for a ring-linked representment."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        assert_no_leaks([req.comment])

        if role not in FRAUD_SIGNOFF_ROLES:
            raise self._deny_access(
                actor_id=actor_id,
                actor_role=role,
                source="approvals.grant_fraud_signoff",
                target_id=action_id,
                detail=f"Role '{role}' is not entitled to grant fraud_lead sign-off.",
            )

        now = now_iso or utc_now_iso()
        stale_violations: list[str] = []

        with self._repo.transaction(immediate=True):
            record = self._repo.get_approval(action_id)
            if record is None:
                raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")
            if record.status != "proposed" or record.approval_stage != "awaiting_fraud_signoff":
                raise ApprovalConflictError(
                    f"Approval '{action_id}' is '{record.status}/{record.approval_stage}', "
                    "not 'proposed/awaiting_fraud_signoff'."
                )
            if actor_id == record.requested_by:
                raise SelfApprovalError(
                    f"Actor '{actor_id}' cannot grant fraud sign-off on their own proposal."
                )

            if record.requires_second_approver:
                next_status = "proposed"
                next_stage = "awaiting_second_approval"
            else:
                next_status = "approved"
                next_stage = "approved"

            candidate = record.model_copy(
                update={
                    "status": next_status,
                    "approval_stage": next_stage,
                    "fraud_signoff_by": actor_id,
                    "fraud_signoff_role": role,
                    "fraud_signoff_at": now,
                    "updated_at": now,
                }
            )
            evaluation = recheck_approval_policy(self._repo, candidate, now_iso=now)
            if evaluation.violations:
                self._reject_stale_in_tx(record, violations=evaluation.violations, now=now)
                stale_violations = evaluation.violations
            else:
                self._persist_signoff_in_tx(candidate, req.comment)
                return candidate

        raise ApprovalPolicyError("; ".join(stale_violations))

    def _persist_signoff_in_tx(self, candidate: ApprovalRecord, comment: str) -> None:
        try:
            self._repo.update_approval(
                candidate,
                expected_status="proposed",
                expected_stage="awaiting_fraud_signoff",
                commit=False,
            )
        except ConcurrentTransitionError as exc:
            raise ApprovalConflictError(str(exc)) from exc
        self._repo.append_audit_log(
            actor_id=candidate.fraud_signoff_by,
            actor_role=candidate.fraud_signoff_role,
            event_type="APPROVAL_FRAUD_SIGNOFF",
            severity="INFO",
            source="approvals.grant_fraud_signoff",
            target_id=candidate.action_id,
            detail=(
                f"Fraud sign-off granted by {candidate.fraud_signoff_by}; "
                f"status={candidate.status}, stage={candidate.approval_stage}."
            ),
            metadata={"comment": comment} if comment else {},
            commit=False,
        )

    def approve_action(
        self,
        action_id: str,
        req: ApproveActionRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Grant primary or second human approval without auto-executing."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        assert_no_leaks([req.comment])

        now = now_iso or utc_now_iso()
        denied_detail: str | None = None
        stale_violations: list[str] = []

        with self._repo.transaction(immediate=True):
            record = self._repo.get_approval(action_id)
            if record is None:
                raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")

            allowed_roles = ACTION_APPROVER_ROLES.get(record.action_type, frozenset())  # type: ignore[arg-type]
            if role not in allowed_roles:
                denied_detail = (
                    f"Role '{role}' is not authorized to approve '{record.action_type}'."
                )
            elif record.status != "proposed":
                raise ApprovalConflictError(
                    f"Approval '{action_id}' is '{record.status}' and cannot be approved."
                )
            elif record.approval_stage == "awaiting_fraud_signoff":
                raise ApprovalPolicyError(
                    "Fraud lead sign-off is required before human approval."
                )
            elif record.approval_stage not in {"awaiting_approval", "awaiting_second_approval"}:
                raise ApprovalConflictError(
                    f"Approval '{action_id}' stage is '{record.approval_stage}'."
                )
            else:
                prior_actors = {
                    record.requested_by,
                    record.fraud_signoff_by,
                    record.approved_by,
                } - {""}
                if actor_id in prior_actors:
                    raise SelfApprovalError(
                        f"Actor '{actor_id}' cannot approve an action they previously "
                        "requested, signed off, or approved."
                    )

                if record.approval_stage == "awaiting_approval":
                    if record.requires_second_approver:
                        next_status = "proposed"
                        next_stage = "awaiting_second_approval"
                        event_type = "APPROVAL_PRIMARY_GRANTED"
                    else:
                        next_status = "approved"
                        next_stage = "approved"
                        event_type = "APPROVAL_GRANTED"
                    candidate = record.model_copy(
                        update={
                            "status": next_status,
                            "approval_stage": next_stage,
                            "approved_by": actor_id,
                            "approved_role": role,
                            "approved_at": now,
                            "updated_at": now,
                        }
                    )
                else:
                    candidate = record.model_copy(
                        update={
                            "status": "approved",
                            "approval_stage": "approved",
                            "second_approver_by": actor_id,
                            "second_approver_role": role,
                            "second_approver_at": now,
                            "updated_at": now,
                        }
                    )
                    event_type = "APPROVAL_GRANTED"

                evaluation = recheck_approval_policy(self._repo, candidate, now_iso=now)
                if evaluation.violations:
                    self._reject_stale_in_tx(record, violations=evaluation.violations, now=now)
                    stale_violations = evaluation.violations
                else:
                    self._persist_approval_in_tx(
                        candidate,
                        expected_status=record.status,
                        expected_stage=record.approval_stage,
                        event_type=event_type,
                        actor_id=actor_id,
                        actor_role=role,
                        comment=req.comment,
                    )
                    return candidate

        if denied_detail is not None:
            raise self._deny_access(
                actor_id=actor_id,
                actor_role=role,
                source="approvals.approve_action",
                target_id=action_id,
                detail=denied_detail,
            )

        raise ApprovalPolicyError("; ".join(stale_violations))

    def _persist_approval_in_tx(
        self,
        candidate: ApprovalRecord,
        *,
        expected_status: str,
        expected_stage: str,
        event_type: str,
        actor_id: str,
        actor_role: str,
        comment: str,
    ) -> None:
        try:
            self._repo.update_approval(
                candidate,
                expected_status=expected_status,
                expected_stage=expected_stage,
                commit=False,
            )
        except ConcurrentTransitionError as exc:
            raise ApprovalConflictError(str(exc)) from exc
        self._repo.append_audit_log(
            actor_id=actor_id,
            actor_role=actor_role,
            event_type=event_type,
            severity="INFO",
            source="approvals.approve_action",
            target_id=candidate.action_id,
            detail=(
                f"Approval step recorded by {actor_id} ({actor_role}); "
                f"status={candidate.status}, stage={candidate.approval_stage}."
            ),
            metadata={"comment": comment} if comment else {},
            commit=False,
        )

    def reject_action(
        self,
        action_id: str,
        req: RejectApprovalRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Reject a proposed or unexecuted approved action with a mandatory reason."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        reason = req.rejection_reason.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        if not reason:
            raise ApprovalPolicyError("rejection_reason must not be empty.")
        assert_no_leaks([reason])

        now = now_iso or utc_now_iso()
        denied_detail: str | None = None

        with self._repo.transaction(immediate=True):
            record = self._repo.get_approval(action_id)
            if record is None:
                raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")

            allowed_roles = (
                ACTION_APPROVER_ROLES.get(record.action_type, frozenset())  # type: ignore[arg-type]
                | FRAUD_SIGNOFF_ROLES
            )
            if role not in allowed_roles:
                denied_detail = (
                    f"Role '{role}' is not authorized to reject '{record.action_type}'."
                )
            elif record.status not in _REJECTABLE_STATUSES:
                raise ApprovalConflictError(
                    f"Approval '{action_id}' is '{record.status}' and cannot be rejected."
                )
            else:
                rejected = record.model_copy(
                    update={
                        "status": "rejected",
                        "approval_stage": "rejected",
                        "rejected_by": actor_id,
                        "rejected_role": role,
                        "rejected_at": now,
                        "rejection_reason": reason,
                        "updated_at": now,
                    }
                )
                try:
                    self._repo.update_approval(
                        rejected,
                        expected_status=record.status,
                        expected_stage=record.approval_stage,
                        commit=False,
                    )
                except ConcurrentTransitionError as exc:
                    raise ApprovalConflictError(str(exc)) from exc
                self._repo.append_audit_log(
                    actor_id=actor_id,
                    actor_role=role,
                    event_type="APPROVAL_REJECTED",
                    severity="MEDIUM",
                    source="approvals.reject_action",
                    target_id=record.action_id,
                    detail=f"Rejected '{record.action_id}': {reason}",
                    commit=False,
                )
                return rejected

        raise self._deny_access(
            actor_id=actor_id,
            actor_role=role,
            source="approvals.reject_action",
            target_id=action_id,
            detail=denied_detail,
        )

    def execute_approval(
        self,
        action_id: str,
        req: ExecuteApprovalRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Explicitly, atomically, and idempotently execute an approved privileged action."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")

        now = now_iso or utc_now_iso()
        denied_detail: str | None = None
        stale_violations: list[str] = []

        try:
            with self._repo.transaction(immediate=True):
                record = self._repo.get_approval(action_id)
                if record is None:
                    raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")

                allowed_roles = ACTION_EXECUTOR_ROLES.get(record.action_type, frozenset())  # type: ignore[arg-type]
                if role not in allowed_roles:
                    denied_detail = (
                        f"Role '{role}' is not authorized to execute '{record.action_type}'."
                    )
                elif record.status == "executed":
                    return record
                elif record.status != "approved":
                    raise ApprovalPolicyError(
                        f"Approval '{action_id}' is in status '{record.status}' "
                        f"(stage='{record.approval_stage}'); all approval gates must be "
                        "completed before execution."
                    )
                else:
                    evaluation = recheck_approval_policy(self._repo, record, now_iso=now)
                    if evaluation.violations:
                        self._reject_stale_in_tx(record, violations=evaluation.violations, now=now)
                        stale_violations = evaluation.violations
                    else:
                        result = execute_action_simulator(self._repo, record, now_iso=now)
                        executed = record.model_copy(
                            update={
                                "status": "executed",
                                "approval_stage": "executed",
                                "executed_at": now,
                                "execution_result": result,
                                "updated_at": now,
                            }
                        )
                        try:
                            self._repo.update_approval(
                                executed,
                                expected_status="approved",
                                commit=False,
                            )
                        except ConcurrentTransitionError as exc:
                            raise ApprovalConflictError(str(exc)) from exc
                        self._repo.append_audit_log(
                            actor_id=actor_id,
                            actor_role=role,
                            event_type="ACTION_EXECUTED",
                            severity="HIGH",
                            source="approvals.execute_approval",
                            target_id=record.action_id,
                            detail=(
                                f"Executed {record.action_type} on {record.target}."
                            ),
                            metadata=result,
                            commit=False,
                        )
                        return executed
        except (ApprovalNotFoundError, ApprovalPolicyError, ApprovalConflictError):
            raise
        except Exception as exc:
            with self._repo.transaction(immediate=True):
                current = self._repo.get_approval(action_id)
                if current is not None and current.status == "approved":
                    failed_record = current.model_copy(
                        update={
                            "status": "failed",
                            "approval_stage": "failed",
                            "execution_result": {"error": str(exc)},
                            "updated_at": now,
                        }
                    )
                    self._repo.update_approval(
                        failed_record,
                        expected_status="approved",
                        commit=False,
                    )
                    self._repo.append_audit_log(
                        actor_id=actor_id,
                        actor_role=role,
                        event_type="ACTION_EXECUTION_FAILED",
                        severity="HIGH",
                        source="approvals.execute_approval",
                        target_id=current.action_id,
                        detail=f"Execution failed for '{current.action_id}': {exc}",
                        commit=False,
                    )
            raise

        if denied_detail is not None:
            raise self._deny_access(
                actor_id=actor_id,
                actor_role=role,
                source="approvals.execute_approval",
                target_id=action_id,
                detail=denied_detail,
            )

        raise ApprovalPolicyError("; ".join(stale_violations))

    def verify_execution(
        self,
        action_id: str,
        req: VerifyActionRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Verify post-execution operational state, update the case, and mark status='verified'."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        assert_no_leaks([req.notes])

        now = now_iso or utc_now_iso()
        denied_detail: str | None = None

        with self._repo.transaction(immediate=True):
            record = self._repo.get_approval(action_id)
            if record is None:
                raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")

            allowed_roles = ACTION_EXECUTOR_ROLES.get(record.action_type, frozenset())  # type: ignore[arg-type]
            if role not in allowed_roles:
                denied_detail = (
                    f"Role '{role}' is not authorized to verify '{record.action_type}'."
                )
            elif record.status == "verified":
                return record
            elif record.status != "executed":
                raise ApprovalConflictError(
                    f"Approval '{action_id}' is '{record.status}', not 'executed'."
                )
            else:
                verification = verify_action_simulator(
                    self._repo,
                    record,
                    now_iso=now,
                    notes=req.notes.strip(),
                )
                verified = record.model_copy(
                    update={
                        "status": "verified",
                        "approval_stage": "verified",
                        "verified_by": actor_id,
                        "verified_role": role,
                        "verified_at": now,
                        "verification_result": verification,
                        "updated_at": now,
                    }
                )
                try:
                    self._repo.update_approval(
                        verified,
                        expected_status="executed",
                        commit=False,
                    )
                except ConcurrentTransitionError as exc:
                    raise ApprovalConflictError(str(exc)) from exc
                self._repo.append_audit_log(
                    actor_id=actor_id,
                    actor_role=role,
                    event_type="ACTION_VERIFIED",
                    severity="INFO",
                    source="approvals.verify_execution",
                    target_id=record.action_id,
                    detail=f"Verified execution of {record.action_type} on {record.target}.",
                    metadata=verification,
                    commit=False,
                )
                return verified

        raise self._deny_access(
            actor_id=actor_id,
            actor_role=role,
            source="approvals.verify_execution",
            target_id=action_id,
            detail=denied_detail,
        )

    def reverse_action(
        self,
        action_id: str,
        req: ReverseActionRequest,
        *,
        now_iso: str | None = None,
    ) -> ApprovalRecord:
        """Reverse an executed or verified privileged action atomically and log ACTION_REVERSED."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        reason = req.reversal_reason.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        if not reason:
            raise ApprovalPolicyError("reversal_reason must not be empty.")
        assert_no_leaks([reason])

        now = now_iso or utc_now_iso()
        denied_detail: str | None = None

        with self._repo.transaction(immediate=True):
            record = self._repo.get_approval(action_id)
            if record is None:
                raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")

            allowed_roles = ACTION_APPROVER_ROLES.get(record.action_type, frozenset())  # type: ignore[arg-type]
            if role not in allowed_roles:
                denied_detail = (
                    f"Role '{role}' is not authorized to reverse '{record.action_type}'."
                )
            elif record.status == "reversed":
                return record
            elif record.status not in _REVERSIBLE_STATUSES:
                raise ApprovalConflictError(
                    f"Approval '{action_id}' is '{record.status}' and cannot be reversed."
                )
            else:
                reversal = reverse_action_simulator(
                    self._repo,
                    record,
                    now_iso=now,
                    reversal_reason=reason,
                )
                reversed_rec = record.model_copy(
                    update={
                        "status": "reversed",
                        "approval_stage": "reversed",
                        "reversed_by": actor_id,
                        "reversed_role": role,
                        "reversed_at": now,
                        "reversal_reason": reason,
                        "reversal_result": reversal,
                        "updated_at": now,
                    }
                )
                try:
                    self._repo.update_approval(
                        reversed_rec,
                        expected_status=record.status,
                        commit=False,
                    )
                except ConcurrentTransitionError as exc:
                    raise ApprovalConflictError(str(exc)) from exc
                self._repo.append_audit_log(
                    actor_id=actor_id,
                    actor_role=role,
                    event_type="ACTION_REVERSED",
                    severity="HIGH",
                    source="approvals.reverse_action",
                    target_id=record.action_id,
                    detail=f"Reversed {record.action_type} on {record.target}: {reason}",
                    metadata=reversal,
                    commit=False,
                )
                return reversed_rec

        raise self._deny_access(
            actor_id=actor_id,
            actor_role=role,
            source="approvals.reverse_action",
            target_id=action_id,
            detail=denied_detail,
        )

    def get_approval(self, action_id: str) -> ApprovalRecord:
        record = self._repo.get_approval(action_id)
        if record is None:
            raise ApprovalNotFoundError(f"Approval '{action_id}' not found.")
        return record

    def list_approvals(
        self,
        *,
        case_id: str | None = None,
        status: str | None = None,
    ) -> list[ApprovalRecord]:
        return self._repo.list_approvals(case_id=case_id, status=status)

    def unmask_token(
        self,
        req: UnmaskTokenRequest,
        *,
        vault: TokenVault | None = None,
    ) -> UnmaskTokenResponse:
        """Unmask a single token from TokenVault for entitled UI roles with immutable audit."""
        role = _normalize_role(req.actor_role)
        actor_id = req.actor_id.strip()
        token = req.token.strip()
        reason = req.reason.strip()
        if not actor_id:
            raise ApprovalPolicyError("actor_id must not be empty.")
        if not token:
            raise ApprovalPolicyError("token must not be empty.")
        if not reason:
            raise ApprovalPolicyError("Unmask reason is required for audit compliance.")
        assert_no_leaks([reason])

        if role not in ENTITLED_UNMASK_ROLES:
            raise self._deny_access(
                actor_id=actor_id,
                actor_role=role,
                source="approvals.unmask_token",
                target_id=token,
                detail=f"Role '{role}' is not entitled to unmask TokenVault entries.",
            )

        active_vault = vault or self._vault
        if active_vault is None:
            raise ValueError("TokenVault is not configured on ApprovalService.")

        try:
            clear_value = active_vault.unmask(token, role)
        except KeyError as exc:
            raise ApprovalNotFoundError(str(exc)) from exc
        except PermissionError as exc:
            raise self._deny_access(
                actor_id=actor_id,
                actor_role=role,
                source="approvals.unmask_token",
                target_id=token,
                detail=str(exc),
            ) from exc

        audit = self._repo.append_audit_log(
            actor_id=actor_id,
            actor_role=role,
            event_type="TOKEN_UNMASKED",
            severity="HIGH",
            source="approvals.unmask_token",
            target_id=token,
            detail=(
                f"Audited unmask of {token} for case={req.case_id or '-'} "
                f"dispute={req.dispute_id or '-'}"
            ),
            metadata={
                "token": token,
                "case_id": req.case_id.strip(),
                "dispute_id": req.dispute_id.strip(),
                "reason": reason,
            },
        )
        return UnmaskTokenResponse(
            token=token,
            clear_value=clear_value,
            audit_event_id=audit.event_id,
            case_id=req.case_id.strip(),
            dispute_id=req.dispute_id.strip(),
        )
