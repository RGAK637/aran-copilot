"""Deterministic POL-07 policy evaluation and role-matrix rules."""

from datetime import UTC, datetime
from decimal import Decimal

from app.approvals.models import (
    SECOND_APPROVER_THRESHOLD_INR,
    ActionType,
    ApprovalStage,
    EvidenceVerification,
    PolicyEvaluation,
)
from app.store.models import ApprovalRecord, StoredChargeback
from app.store.repository import OperationalRepository, utc_now_iso

REQUEST_ALLOWED_ROLES = frozenset(
    {
        "fraud_analyst",
        "fraud_lead",
        "dispute_analyst",
        "compliance_officer",
        "service_copilot",
    }
)

# POL-07 + DOC-INT-R03: ring-linked representment requires fraud_lead sign-off specifically.
FRAUD_SIGNOFF_ROLES = frozenset({"fraud_lead"})

# Action-specific human approver allow-lists (service_copilot and readonly_viewer are excluded).
ACTION_APPROVER_ROLES: dict[ActionType, frozenset[str]] = {
    "submit_representment": frozenset({"dispute_analyst", "fraud_lead", "compliance_officer"}),
    "accept_chargeback": frozenset({"dispute_analyst", "fraud_lead", "compliance_officer"}),
    "hold_merchant_payout": frozenset({"fraud_lead", "compliance_officer"}),
    "release_merchant_payout": frozenset({"fraud_lead", "compliance_officer"}),
}

ACTION_EXECUTOR_ROLES = ACTION_APPROVER_ROLES
EVIDENCE_VERIFIER_ROLES = frozenset(
    {"dispute_analyst", "fraud_analyst", "fraud_lead", "compliance_officer"}
)
RING_REASON_CODES = frozenset({"SHARED_DEVICE", "SHARED_SUBNET"})


def parse_iso_utc(value: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp (supporting trailing 'Z')."""
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _detect_operational_ring_linkage(
    repo: OperationalRepository,
    *,
    txn_id: str,
    case_id: str,
) -> tuple[bool, list[str], list[str]]:
    """Detect ring linkage strictly from operational cases/rings/scores (never ground truth)."""
    ring_case_ids: list[str] = []
    signals: list[str] = []

    ring_records = repo.get_operational_ring_links(txn_id=txn_id, case_id=case_id)
    for rec in ring_records:
        ring_case_ids.append(rec.case_id)
        signals.append(f"ring_registry:{rec.ring_id}({rec.lifecycle_status})")

    if repo.has_operational_ring_case_link(txn_id=txn_id, case_id=case_id):
        if not ring_case_ids and case_id:
            ring_case_ids.append(case_id)
        if not signals:
            signals.append("operational_ring_case")

    if txn_id:
        current_score = repo.get_current_score_history(txn_id)
        if current_score is not None:
            matched_codes = sorted(RING_REASON_CODES.intersection(current_score.reason_codes))
            if matched_codes:
                signals.extend(f"score_reason:{code}" for code in matched_codes)

    return bool(signals), sorted(set(ring_case_ids)), sorted(set(signals))


def _validate_delivery_proof_evidence(
    repo: OperationalRepository,
    *,
    chargeback: StoredChargeback,
    case_id: str,
    cited_evidence_ids: list[str],
    verification: EvidenceVerification | None,
) -> tuple[bool, list[str], list[str]]:
    """Verify cited evidence and explicit trusted recipient-signed delivery proof status."""
    violations: list[str] = []
    normalized_cited = [doc_id.strip() for doc_id in cited_evidence_ids if doc_id.strip()]

    if verification is None:
        violations.append(
            "POL-07 requires an explicit recipient-signed delivery proof verification record."
        )
        return False, normalized_cited, violations

    doc_id = verification.doc_id.strip()
    if not doc_id:
        violations.append("Evidence verification must reference a non-empty doc_id.")
        return False, normalized_cited, violations

    if doc_id not in normalized_cited:
        normalized_cited.append(doc_id)

    doc = repo.get_document(doc_id, actor_role="system", actor_id="policy_engine")
    if doc is None:
        violations.append(f"Cited delivery proof document '{doc_id}' does not exist.")
        return False, normalized_cited, violations

    linked_to_dispute = (
        doc_id in chargeback.evidence_refs
        or (case_id and doc.case_id == case_id)
        or doc.metadata.get("linked_dispute") == chargeback.dispute_id
    )
    if not linked_to_dispute:
        violations.append(
            f"Document '{doc_id}' is not linked to dispute '{chargeback.dispute_id}'."
        )

    verifier_role = verification.verified_role.strip().lower()
    if not verification.verified_by.strip() or verifier_role not in EVIDENCE_VERIFIER_ROLES:
        violations.append(
            "Delivery proof verification must be attested by an authorized human reviewer role."
        )

    if not verification.verified_recipient_signed:
        violations.append(
            f"Delivery proof '{doc_id}' does not have confirmed recipient-signed verification."
        )

    return not violations, normalized_cited, violations


def evaluate_action_policy(
    repo: OperationalRepository,
    *,
    action_type: ActionType,
    case_id: str = "",
    dispute_id: str = "",
    merchant_id: str = "",
    amount: Decimal | float = Decimal("0.00"),
    cited_evidence_ids: list[str] | None = None,
    evidence_verification: EvidenceVerification | None = None,
    now_iso: str | None = None,
) -> PolicyEvaluation:
    """Evaluate POL-07 and risk-operation gates against current operational state."""
    reference_ts = now_iso or utc_now_iso()
    violations: list[str] = []
    notes: list[str] = []
    cited = [item.strip() for item in (cited_evidence_ids or []) if item.strip()]
    amount_dec = Decimal(str(amount)).quantize(Decimal("0.01"))

    if action_type in {"submit_representment", "accept_chargeback"}:
        if not dispute_id.strip():
            violations.append(f"Action '{action_type}' requires a dispute_id.")
            return PolicyEvaluation(
                action_type=action_type,
                cited_evidence_ids=cited,
                violations=violations,
            )
        cb = repo.get_chargeback(dispute_id.strip())
        if cb is None:
            violations.append(f"Chargeback '{dispute_id}' not found.")
            return PolicyEvaluation(
                action_type=action_type,
                cited_evidence_ids=cited,
                violations=violations,
            )
        effective_amount = Decimal(str(cb.amount_inr)).quantize(Decimal("0.01"))
        requires_second = effective_amount > SECOND_APPROVER_THRESHOLD_INR
        if requires_second:
            notes.append(
                f"Amount {effective_amount} INR exceeds {SECOND_APPROVER_THRESHOLD_INR} "
                "INR; second approver required."
            )

        if action_type == "accept_chargeback":
            return PolicyEvaluation(
                action_type=action_type,
                requires_fraud_signoff=False,
                requires_second_approver=requires_second,
                due_at=cb.due_at,
                cited_evidence_ids=cited,
                initial_status="proposed",
                initial_stage="awaiting_approval",
                violations=violations,
                notes=notes,
            )

        # POL-07 representment checks:
        due_date_ok = True
        try:
            ref_dt = parse_iso_utc(reference_ts)
            due_dt = parse_iso_utc(cb.due_at)
            if ref_dt > due_dt:
                due_date_ok = False
                violations.append(
                    f"POL-07 representment due date exceeded (due_at={cb.due_at}, "
                    f"checked_at={reference_ts})."
                )
        except ValueError as exc:
            due_date_ok = False
            violations.append(f"Invalid chargeback due_at timestamp '{cb.due_at}': {exc}")

        proof_ok, normalized_cited, proof_violations = _validate_delivery_proof_evidence(
            repo,
            chargeback=cb,
            case_id=case_id,
            cited_evidence_ids=cited,
            verification=evidence_verification,
        )
        violations.extend(proof_violations)

        ring_linked, ring_case_ids, ring_signals = _detect_operational_ring_linkage(
            repo,
            txn_id=cb.txn_id,
            case_id=case_id,
        )
        if ring_linked:
            notes.append(
                "Transaction is linked to an operational fraud ring; fraud_lead sign-off required."
            )

        initial_stage: ApprovalStage = (
            "awaiting_fraud_signoff" if ring_linked else "awaiting_approval"
        )
        return PolicyEvaluation(
            action_type=action_type,
            requires_fraud_signoff=ring_linked,
            requires_second_approver=requires_second,
            ring_linked=ring_linked,
            ring_case_ids=ring_case_ids,
            ring_signals=ring_signals,
            due_date_ok=due_date_ok,
            due_at=cb.due_at,
            delivery_proof_ok=proof_ok,
            cited_evidence_ids=normalized_cited,
            initial_status="proposed",
            initial_stage=initial_stage,
            violations=violations,
            notes=notes,
        )

    # Merchant payout hold / release actions
    if not merchant_id.strip():
        violations.append(f"Action '{action_type}' requires a merchant_id.")
    elif repo.get_merchant_profile(merchant_id.strip()) is None:
        violations.append(f"Merchant profile '{merchant_id}' not found.")

    requires_second = amount_dec > SECOND_APPROVER_THRESHOLD_INR
    if requires_second:
        notes.append(
            f"Amount {amount_dec} INR exceeds {SECOND_APPROVER_THRESHOLD_INR} INR; "
            "second approver required."
        )

    return PolicyEvaluation(
        action_type=action_type,
        requires_fraud_signoff=False,
        requires_second_approver=requires_second,
        cited_evidence_ids=cited,
        initial_status="proposed",
        initial_stage="awaiting_approval",
        violations=violations,
        notes=notes,
    )


def recheck_approval_policy(
    repo: OperationalRepository,
    record: ApprovalRecord,
    *,
    now_iso: str | None = None,
) -> PolicyEvaluation:
    """Re-evaluate policy gates at approval or execution to catch stale/invalidated proposals."""
    payload = dict(record.payload)
    raw_cited = payload.get("cited_evidence_ids", [])
    cited = [str(item) for item in raw_cited] if isinstance(raw_cited, list) else []

    raw_ver = payload.get("evidence_verification")
    verification: EvidenceVerification | None = None
    if isinstance(raw_ver, dict):
        verification = EvidenceVerification.model_validate(raw_ver)

    merchant_id = str(payload.get("merchant_id", ""))
    evaluation = evaluate_action_policy(
        repo,
        action_type=record.action_type,  # type: ignore[arg-type]
        case_id=record.case_id,
        dispute_id=record.dispute_id,
        merchant_id=merchant_id,
        amount=record.amount,
        cited_evidence_ids=cited,
        evidence_verification=verification,
        now_iso=now_iso,
    )

    if evaluation.requires_fraud_signoff and not record.fraud_signoff_by:
        evaluation.violations.append(
            "Operational fraud-ring linkage requires fraud_lead sign-off before proceeding."
        )

    if (
        evaluation.requires_second_approver
        and record.status == "approved"
        and not record.second_approver_by
    ):
        evaluation.violations.append(
            "POL-07 requires a distinct second approver before execution."
        )

    return evaluation
