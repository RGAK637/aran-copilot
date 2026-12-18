"""Idempotent simulator execution, verification, and reversal for privileged actions."""

from app.approvals.models import ApprovalConflictError, ApprovalNotFoundError, ApprovalPolicyError
from app.store.models import ApprovalRecord
from app.store.repository import OperationalRepository


def execute_action_simulator(
    repo: OperationalRepository,
    record: ApprovalRecord,
    *,
    now_iso: str,
) -> dict[str, object]:
    """Execute an approved action against operational state without committing."""
    action = record.action_type

    if action == "submit_representment":
        cb = repo.get_chargeback(record.dispute_id)
        if cb is None:
            raise ApprovalNotFoundError(f"Chargeback '{record.dispute_id}' not found.")
        if cb.status != "open":
            raise ApprovalPolicyError(
                f"Chargeback '{cb.dispute_id}' is '{cb.status}' and cannot submit representment."
            )
        prev_status = cb.status
        prev_outcome = cb.outcome
        repo.update_chargeback_status(
            cb.dispute_id,
            status="representment_submitted",
            outcome="",
            commit=False,
        )
        repo.append_case_operational_note(
            record.case_id,
            note=f"Action {record.action_id}: representment submitted for {cb.dispute_id}.",
            updated_at=now_iso,
            commit=False,
        )
        cited = record.payload.get("cited_evidence_ids", [])
        return {
            "simulator": "card_network_representment_v1",
            "action_type": action,
            "action_id": record.action_id,
            "dispute_id": cb.dispute_id,
            "txn_id": cb.txn_id,
            "network": cb.network,
            "amount": str(record.amount),
            "currency": record.currency,
            "cited_evidence_ids": cited if isinstance(cited, list) else [],
            "network_receipt_id": f"SIM-REP-{record.action_id}",
            "previous_chargeback_status": prev_status,
            "previous_chargeback_outcome": prev_outcome,
            "new_chargeback_status": "representment_submitted",
            "executed_at": now_iso,
        }

    if action == "accept_chargeback":
        cb = repo.get_chargeback(record.dispute_id)
        if cb is None:
            raise ApprovalNotFoundError(f"Chargeback '{record.dispute_id}' not found.")
        if cb.status != "open":
            raise ApprovalPolicyError(
                f"Chargeback '{cb.dispute_id}' is '{cb.status}' and cannot be accepted."
            )
        prev_status = cb.status
        prev_outcome = cb.outcome
        repo.update_chargeback_status(
            cb.dispute_id,
            status="closed",
            outcome="lost",
            commit=False,
        )
        repo.append_case_operational_note(
            record.case_id,
            note=f"Action {record.action_id}: chargeback {cb.dispute_id} accepted (closed/lost).",
            updated_at=now_iso,
            commit=False,
        )
        return {
            "simulator": "card_network_representment_v1",
            "action_type": action,
            "action_id": record.action_id,
            "dispute_id": cb.dispute_id,
            "txn_id": cb.txn_id,
            "network": cb.network,
            "amount": str(record.amount),
            "currency": record.currency,
            "network_receipt_id": f"SIM-ACC-{record.action_id}",
            "previous_chargeback_status": prev_status,
            "previous_chargeback_outcome": prev_outcome,
            "new_chargeback_status": "closed",
            "outcome": "lost",
            "executed_at": now_iso,
        }

    if action in {"hold_merchant_payout", "release_merchant_payout"}:
        merchant_id = str(record.payload.get("merchant_id", "")).strip() or record.target
        merchant = repo.get_merchant_profile(merchant_id)
        if merchant is None:
            raise ApprovalNotFoundError(f"Merchant profile '{merchant_id}' not found.")
        hold_active = action == "hold_merchant_payout"
        updated_merchant = repo.update_merchant_payout_hold(
            merchant_id,
            payout_hold_active=hold_active,
            updated_at=now_iso,
            commit=False,
        )
        repo.append_case_operational_note(
            record.case_id,
            note=(
                f"Action {record.action_id}: merchant {merchant_id} "
                f"payout_hold_active={hold_active}."
            ),
            updated_at=now_iso,
            commit=False,
        )
        return {
            "simulator": "merchant_settlement_control_v1",
            "action_type": action,
            "action_id": record.action_id,
            "merchant_id": merchant_id,
            "previous_payout_hold_active": merchant.payout_hold_active,
            "payout_hold_active": (
                updated_merchant.payout_hold_active if updated_merchant else hold_active
            ),
            "settlement_ref": f"SIM-STL-{record.action_id}",
            "executed_at": now_iso,
        }

    raise ApprovalPolicyError(f"Unsupported privileged action type '{action}'.")


def verify_action_simulator(
    repo: OperationalRepository,
    record: ApprovalRecord,
    *,
    now_iso: str,
    notes: str = "",
) -> dict[str, object]:
    """Verify post-execution operational state and update the linked operational case."""
    action = record.action_type

    if action == "submit_representment":
        cb = repo.get_chargeback(record.dispute_id)
        if cb is None:
            raise ApprovalNotFoundError(f"Chargeback '{record.dispute_id}' not found.")
        if cb.status != "representment_submitted":
            raise ApprovalConflictError(
                f"Expected chargeback '{cb.dispute_id}' status 'representment_submitted', "
                f"found '{cb.status}'."
            )
        case_updated = repo.append_case_operational_note(
            record.case_id,
            note=f"Action {record.action_id}: verified representment for {cb.dispute_id}.",
            updated_at=now_iso,
            commit=False,
        )
        return {
            "verified": True,
            "action_id": record.action_id,
            "dispute_id": cb.dispute_id,
            "observed_chargeback_status": cb.status,
            "case_updated": case_updated,
            "notes": notes,
            "verified_at": now_iso,
        }

    if action == "accept_chargeback":
        cb = repo.get_chargeback(record.dispute_id)
        if cb is None:
            raise ApprovalNotFoundError(f"Chargeback '{record.dispute_id}' not found.")
        if cb.status != "closed" or cb.outcome != "lost":
            raise ApprovalConflictError(
                f"Expected chargeback '{cb.dispute_id}' closed/lost, "
                f"found '{cb.status}'/'{cb.outcome}'."
            )
        case_updated = repo.append_case_operational_note(
            record.case_id,
            note=f"Action {record.action_id}: verified chargeback acceptance for {cb.dispute_id}.",
            updated_at=now_iso,
            commit=False,
        )
        return {
            "verified": True,
            "action_id": record.action_id,
            "dispute_id": cb.dispute_id,
            "observed_chargeback_status": cb.status,
            "observed_outcome": cb.outcome,
            "case_updated": case_updated,
            "notes": notes,
            "verified_at": now_iso,
        }

    if action in {"hold_merchant_payout", "release_merchant_payout"}:
        merchant_id = str(record.payload.get("merchant_id", "")).strip() or record.target
        merchant = repo.get_merchant_profile(merchant_id)
        if merchant is None:
            raise ApprovalNotFoundError(f"Merchant profile '{merchant_id}' not found.")
        expected_hold = action == "hold_merchant_payout"
        if merchant.payout_hold_active is not expected_hold:
            raise ApprovalConflictError(
                f"Expected merchant '{merchant_id}' payout_hold_active={expected_hold}, "
                f"found {merchant.payout_hold_active}."
            )
        case_updated = repo.append_case_operational_note(
            record.case_id,
            note=(
                f"Action {record.action_id}: verified merchant {merchant_id} "
                f"payout_hold_active={merchant.payout_hold_active}."
            ),
            updated_at=now_iso,
            commit=False,
        )
        return {
            "verified": True,
            "action_id": record.action_id,
            "merchant_id": merchant_id,
            "observed_payout_hold_active": merchant.payout_hold_active,
            "case_updated": case_updated,
            "notes": notes,
            "verified_at": now_iso,
        }

    raise ApprovalPolicyError(f"Unsupported privileged action type '{action}'.")


def reverse_action_simulator(
    repo: OperationalRepository,
    record: ApprovalRecord,
    *,
    now_iso: str,
    reversal_reason: str,
) -> dict[str, object]:
    """Execute a compensating reversal for an executed or verified privileged action."""
    action = record.action_type

    if action in {"submit_representment", "accept_chargeback"}:
        cb = repo.get_chargeback(record.dispute_id)
        if cb is None:
            raise ApprovalNotFoundError(f"Chargeback '{record.dispute_id}' not found.")
        prev_status = str(record.execution_result.get("previous_chargeback_status", "open"))
        prev_outcome = str(record.execution_result.get("previous_chargeback_outcome", ""))
        repo.update_chargeback_status(
            cb.dispute_id,
            status=prev_status,
            outcome=prev_outcome,
            commit=False,
        )
        case_updated = repo.append_case_operational_note(
            record.case_id,
            note=(
                f"Action {record.action_id}: reversed {action} on {cb.dispute_id} "
                f"(restored status={prev_status})."
            ),
            updated_at=now_iso,
            commit=False,
        )
        return {
            "simulator": "card_network_representment_v1",
            "reversed_action_type": action,
            "action_id": record.action_id,
            "dispute_id": cb.dispute_id,
            "restored_chargeback_status": prev_status,
            "restored_outcome": prev_outcome,
            "reversal_receipt_id": f"SIM-REV-{record.action_id}",
            "reversal_reason": reversal_reason,
            "case_updated": case_updated,
            "reversed_at": now_iso,
        }

    if action in {"hold_merchant_payout", "release_merchant_payout"}:
        merchant_id = str(record.payload.get("merchant_id", "")).strip() or record.target
        merchant = repo.get_merchant_profile(merchant_id)
        if merchant is None:
            raise ApprovalNotFoundError(f"Merchant profile '{merchant_id}' not found.")
        default_prev = action != "hold_merchant_payout"
        prev_hold = bool(record.execution_result.get("previous_payout_hold_active", default_prev))
        updated_merchant = repo.update_merchant_payout_hold(
            merchant_id,
            payout_hold_active=prev_hold,
            updated_at=now_iso,
            commit=False,
        )
        case_updated = repo.append_case_operational_note(
            record.case_id,
            note=(
                f"Action {record.action_id}: reversed {action} on {merchant_id} "
                f"(restored payout_hold_active={prev_hold})."
            ),
            updated_at=now_iso,
            commit=False,
        )
        return {
            "simulator": "merchant_settlement_control_v1",
            "reversed_action_type": action,
            "action_id": record.action_id,
            "merchant_id": merchant_id,
            "restored_payout_hold_active": (
                updated_merchant.payout_hold_active if updated_merchant else prev_hold
            ),
            "reversal_receipt_id": f"SIM-REV-{record.action_id}",
            "reversal_reason": reversal_reason,
            "case_updated": case_updated,
            "reversed_at": now_iso,
        }

    raise ApprovalPolicyError(f"Unsupported privileged action type '{action}'.")
