"""Tests for PDF privileged-action audit schema, POL-07 dual approvals, verify/reverse, and unmask."""

import sqlite3
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from app.approvals import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalPermissionError,
    ApprovalPolicyError,
    ApprovalService,
    ApproveActionRequest,
    CreateApprovalRequest,
    EvidenceVerification,
    ExecuteApprovalRequest,
    FraudSignoffRequest,
    RejectApprovalRequest,
    ReverseActionRequest,
    SelfApprovalError,
    UnmaskTokenRequest,
    VerifyActionRequest,
)
from app.scoring import run_scoring_on_repo
from app.security.leakage import assert_no_leaks
from app.security.vault import TokenVault
from app.store import (
    OperationalRepository,
    connect_db,
    init_operational_schema,
    seed_from_masked_dir,
)
from app.store.models import ApprovalRecord

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"
BEFORE_DUE = "2026-11-25T10:00:00Z"
AFTER_DUE = "2026-12-01T00:05:00Z"

_FORBIDDEN_RAW_VALUES = (
    "Rahul Kumar",
    "Rohan Kapoor",
    "14 MG Road",
    "411001",
    "+91 98220 77310",
    "4532 0188 7721 4417",
    "4532018877214417",
    "sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4",
    "103.21.44.18",
    "49.205.12.9",
)


def _setup_repo(
    tmp_path: Path, *, scored: bool = True
) -> tuple[sqlite3.Connection, OperationalRepository]:
    db_path = tmp_path / "aranpay_approvals.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    conn = connect_db(db_path)
    repo = OperationalRepository(conn)
    if scored:
        run_scoring_on_repo(repo)
    return conn, repo


def _valid_ev_0412() -> EvidenceVerification:
    return EvidenceVerification(
        doc_id="EV-0412",
        verified_recipient_signed=True,
        verified_by="dispute-analyst-1",
        verified_role="dispute_analyst",
        verified_at="2026-11-25T09:30:00Z",
        notes="Courier proof signature verified against delivery manifest.",
    )


def _rep_request(
    *,
    actor_id: str = "dispute-analyst-1",
    actor_role: str = "dispute_analyst",
    case_id: str = "",
    dispute_id: str = "CB-77812",
    amount: Decimal | None = None,
    idempotency_key: str | None = None,
    cited_evidence_ids: list[str] | None = None,
    evidence_verification: EvidenceVerification | None = None,
) -> CreateApprovalRequest:
    return CreateApprovalRequest(
        action_type="submit_representment",
        actor_id=actor_id,
        actor_role=actor_role,
        case_id=case_id,
        dispute_id=dispute_id,
        amount=amount,
        reason="Contest goods-not-received claim with verified courier delivery proof.",
        expected_impact="Recovers 24000.00 INR disputed amount if network accepts proof.",
        rollback_plan="Issue network representment recall / accept chargeback if fraud confirmed.",
        cited_evidence_ids=cited_evidence_ids if cited_evidence_ids is not None else ["EV-0412"],
        evidence_verification=evidence_verification,
        idempotency_key=idempotency_key,
    )


def test_pol07_ignores_ground_truth_seed_before_operational_scoring(tmp_path: Path) -> None:
    conn, repo = _setup_repo(tmp_path, scored=False)
    try:
        service = ApprovalService(repo)
        # Before run_scoring_on_repo, only CASE-R03 (origin='ground_truth_seed') exists.
        # Ground-truth seeded cases & gt_ring_id must NOT trigger fraud sign-off.
        proposed = service.request_action(
            _rep_request(
                case_id="CASE-R03",
                evidence_verification=_valid_ev_0412(),
            ),
            now_iso=BEFORE_DUE,
        )
        assert proposed.requires_fraud_signoff is False
        assert proposed.requires_second_approver is True
        assert proposed.status == "proposed"
        assert proposed.approval_stage == "awaiting_approval"

        # Once operational scoring runs and creates an operational ring on T1,
        # rechecking the unapproved request catches the new operational ring link.
        run_scoring_on_repo(repo)
        with pytest.raises(ApprovalPolicyError, match="fraud_lead sign-off"):
            service.approve_action(
                proposed.action_id,
                ApproveActionRequest(actor_id="dispute-analyst-2", actor_role="dispute_analyst"),
                now_iso=BEFORE_DUE,
            )
    finally:
        conn.close()


def test_pol07_cb77812_full_pdf_lifecycle_proposed_to_verified_and_reversed(tmp_path: Path) -> None:
    conn, repo = _setup_repo(tmp_path, scored=True)
    try:
        service = ApprovalService(repo)
        op_rings = repo.get_operational_ring_links(txn_id="T1")
        assert len(op_rings) == 1
        op_case_id = op_rings[0].case_id

        req = _rep_request(
            actor_id="copilot-agent",
            actor_role="service_copilot",
            case_id=op_case_id,
            cited_evidence_ids=["EV-0412", "EV-0413"],
            evidence_verification=_valid_ev_0412(),
            idempotency_key="rep-cb-77812-v1",
        )
        created = service.request_action(req, now_iso=BEFORE_DUE)

        # Verify PDF audit schema fields
        parsed_uuid = uuid.UUID(created.action_id)
        assert str(parsed_uuid) == created.action_id
        assert created.target == "CB-77812"
        assert created.amount == Decimal("24000.00")
        assert created.status == "proposed"
        assert created.approval_stage == "awaiting_fraud_signoff"
        assert created.requires_fraud_signoff is True
        assert created.requires_second_approver is True
        assert created.evidence == "EV-0412, EV-0413"
        assert "Recovers 24000.00 INR" in created.expected_impact
        assert "recall" in created.rollback_plan

        # Cannot approve or execute before fraud_lead sign-off
        with pytest.raises(ApprovalPolicyError, match="Fraud lead sign-off"):
            service.approve_action(
                created.action_id,
                ApproveActionRequest(actor_id="dispute-2", actor_role="dispute_analyst"),
                now_iso=BEFORE_DUE,
            )
        with pytest.raises(ApprovalPolicyError, match="all approval gates"):
            service.execute_approval(
                created.action_id,
                ExecuteApprovalRequest(actor_id="dispute-2", actor_role="dispute_analyst"),
                now_iso=BEFORE_DUE,
            )

        # Compliance officer cannot perform fraud_lead sign-off
        with pytest.raises(ApprovalPermissionError):
            service.grant_fraud_signoff(
                created.action_id,
                FraudSignoffRequest(actor_id="comp-1", actor_role="compliance_officer"),
                now_iso=BEFORE_DUE,
            )

        # fraud_lead signs off -> still proposed, stage=awaiting_second_approval
        signed = service.grant_fraud_signoff(
            created.action_id,
            FraudSignoffRequest(
                actor_id="fraud-lead-1",
                actor_role="fraud_lead",
                comment="Ring review complete; allow representment with dual sign-off.",
            ),
            now_iso=BEFORE_DUE,
        )
        assert signed.status == "proposed"
        assert signed.approval_stage == "awaiting_second_approval"
        assert signed.fraud_signoff_by == "fraud-lead-1"

        # No self-approval: fraud-lead-1 cannot also act as second approver
        with pytest.raises(SelfApprovalError):
            service.approve_action(
                created.action_id,
                ApproveActionRequest(actor_id="fraud-lead-1", actor_role="fraud_lead"),
                now_iso=BEFORE_DUE,
            )

        # service_copilot cannot approve
        with pytest.raises(ApprovalPermissionError):
            service.approve_action(
                created.action_id,
                ApproveActionRequest(actor_id="copilot-2", actor_role="service_copilot"),
                now_iso=BEFORE_DUE,
            )

        # Distinct dispute_analyst grants second approval -> approved (NOT executed yet)
        approved = service.approve_action(
            created.action_id,
            ApproveActionRequest(actor_id="dispute-lead-1", actor_role="dispute_analyst"),
            now_iso=BEFORE_DUE,
        )
        assert approved.status == "approved"
        assert approved.approval_stage == "approved"
        assert approved.second_approver_by == "dispute-lead-1"
        cb_before_exec = repo.get_chargeback("CB-77812")
        assert cb_before_exec is not None and cb_before_exec.status == "open"

        # Explicit execution runs simulator & updates chargebacks + operational case atomically
        executed = service.execute_approval(
            created.action_id,
            ExecuteApprovalRequest(actor_id="dispute-lead-1", actor_role="dispute_analyst"),
            now_iso=BEFORE_DUE,
        )
        assert executed.status == "executed"
        assert executed.execution_result["new_chargeback_status"] == "representment_submitted"
        cb_after_exec = repo.get_chargeback("CB-77812")
        assert cb_after_exec is not None and cb_after_exec.status == "representment_submitted"

        # Idempotent re-execution returns same result without extra ACTION_EXECUTED audit log
        exec_logs_before = repo.list_audit_logs(event_type="ACTION_EXECUTED")
        re_executed = service.execute_approval(
            created.action_id,
            ExecuteApprovalRequest(actor_id="dispute-lead-1", actor_role="dispute_analyst"),
            now_iso=BEFORE_DUE,
        )
        exec_logs_after = repo.list_audit_logs(event_type="ACTION_EXECUTED")
        assert re_executed.status == "executed"
        assert len(exec_logs_before) == len(exec_logs_after) == 1

        # Verify step -> verified + operational case updated + ACTION_VERIFIED audit log
        with pytest.raises(ApprovalPermissionError):
            service.verify_execution(
                created.action_id,
                VerifyActionRequest(actor_id="copilot-1", actor_role="service_copilot"),
                now_iso=BEFORE_DUE,
            )
        verified = service.verify_execution(
            created.action_id,
            VerifyActionRequest(
                actor_id="dispute-lead-1",
                actor_role="dispute_analyst",
                notes="Network representment state confirmed.",
            ),
            now_iso=BEFORE_DUE,
        )
        assert verified.status == "verified"
        assert verified.verified_by == "dispute-lead-1"
        assert verified.verification_result["verified"] is True
        assert verified.verification_result["case_updated"] is True
        case_detail = repo.get_case_detail(op_case_id, actor_role="dispute_analyst")
        assert case_detail is not None
        assert "verified representment for CB-77812" in case_detail.case.summary

        # Reversal step -> reversed + restores chargeback + ACTION_REVERSED audit log
        reversed_rec = service.reverse_action(
            created.action_id,
            ReverseActionRequest(
                actor_id="fraud-lead-1",
                actor_role="fraud_lead",
                reversal_reason="Confirmed coordinated ring collusion on R-03; recall representment.",
            ),
            now_iso=BEFORE_DUE,
        )
        assert reversed_rec.status == "reversed"
        assert reversed_rec.reversed_by == "fraud-lead-1"
        assert reversed_rec.reversal_result["restored_chargeback_status"] == "open"
        cb_after_rev = repo.get_chargeback("CB-77812")
        assert cb_after_rev is not None and cb_after_rev.status == "open"

        # Audit trail covers every lifecycle transition
        audit_types = {log.event_type for log in repo.list_audit_logs(limit=200)}
        assert {
            "ACTION_PROPOSED",
            "APPROVAL_FRAUD_SIGNOFF",
            "APPROVAL_GRANTED",
            "ACTION_EXECUTED",
            "ACTION_VERIFIED",
            "ACTION_REVERSED",
        }.issubset(audit_types)
    finally:
        conn.close()


def test_proposal_requires_impact_rollback_reason_and_explicit_evidence(tmp_path: Path) -> None:
    conn, repo = _setup_repo(tmp_path, scored=True)
    try:
        service = ApprovalService(repo)

        # Missing expected_impact / rollback_plan rejected
        with pytest.raises(ApprovalPolicyError, match="expected_impact"):
            service.request_action(
                CreateApprovalRequest(
                    action_type="hold_merchant_payout",
                    actor_id="fraud-analyst-1",
                    actor_role="fraud_analyst",
                    merchant_id="M-20431",
                    reason="Hold payout",
                    rollback_plan="Release hold",
                ),
                now_iso=BEFORE_DUE,
            )
        with pytest.raises(ApprovalPolicyError, match="rollback_plan"):
            service.request_action(
                CreateApprovalRequest(
                    action_type="hold_merchant_payout",
                    actor_id="fraud-analyst-1",
                    actor_role="fraud_analyst",
                    merchant_id="M-20431",
                    reason="Hold payout",
                    expected_impact="Pauses settlement for M-20431",
                ),
                now_iso=BEFORE_DUE,
            )

        # EV-0412 text says "Signature captured", but without explicit verification it MUST fail.
        with pytest.raises(ApprovalPolicyError, match="explicit recipient-signed delivery proof"):
            service.request_action(
                _rep_request(evidence_verification=None),
                now_iso=BEFORE_DUE,
            )

        # Unverified recipient signature flag is rejected.
        with pytest.raises(ApprovalPolicyError, match="confirmed recipient-signed verification"):
            service.request_action(
                _rep_request(
                    evidence_verification=EvidenceVerification(
                        doc_id="EV-0412",
                        verified_recipient_signed=False,
                        verified_by="dispute-1",
                        verified_role="dispute_analyst",
                    )
                ),
                now_iso=BEFORE_DUE,
            )

        # service_copilot cannot attest evidence verification.
        with pytest.raises(ApprovalPolicyError, match="authorized human reviewer"):
            service.request_action(
                _rep_request(
                    evidence_verification=EvidenceVerification(
                        doc_id="EV-0412",
                        verified_recipient_signed=True,
                        verified_by="copilot",
                        verified_role="service_copilot",
                    )
                ),
                now_iso=BEFORE_DUE,
            )

        # Spoofing a lower amount to bypass >20k INR second approver is blocked.
        with pytest.raises(ApprovalPolicyError, match="does not match authoritative"):
            service.request_action(
                _rep_request(
                    amount=Decimal("15000.00"),
                    evidence_verification=_valid_ev_0412(),
                ),
                now_iso=BEFORE_DUE,
            )
    finally:
        conn.close()


def test_stale_approval_recheck_rejects_expired_representment_at_execution(
    tmp_path: Path,
) -> None:
    conn, repo = _setup_repo(tmp_path, scored=True)
    try:
        service = ApprovalService(repo)
        # Overdue at request time -> blocked immediately
        with pytest.raises(ApprovalPolicyError, match="due date exceeded"):
            service.request_action(
                _rep_request(evidence_verification=_valid_ev_0412()),
                now_iso=AFTER_DUE,
            )

        # Created & approved before deadline, then execution attempted after due_at -> rejected!
        created = service.request_action(
            _rep_request(evidence_verification=_valid_ev_0412()),
            now_iso=BEFORE_DUE,
        )
        service.grant_fraud_signoff(
            created.action_id,
            FraudSignoffRequest(actor_id="fraud-lead-1", actor_role="fraud_lead"),
            now_iso=BEFORE_DUE,
        )
        service.approve_action(
            created.action_id,
            ApproveActionRequest(actor_id="dispute-2", actor_role="dispute_analyst"),
            now_iso=BEFORE_DUE,
        )

        with pytest.raises(ApprovalPolicyError, match="due date exceeded"):
            service.execute_approval(
                created.action_id,
                ExecuteApprovalRequest(actor_id="dispute-2", actor_role="dispute_analyst"),
                now_iso=AFTER_DUE,
            )

        stale = service.get_approval(created.action_id)
        assert stale.status == "rejected"
        assert stale.rejected_by == "system"
        cb = repo.get_chargeback("CB-77812")
        assert cb is not None and cb.status == "open"
    finally:
        conn.close()


def test_ordinary_payout_hold_execute_verify_and_reverse(tmp_path: Path) -> None:
    conn, repo = _setup_repo(tmp_path, scored=True)
    try:
        service = ApprovalService(repo)
        hold_req = service.request_action(
            CreateApprovalRequest(
                action_type="hold_merchant_payout",
                actor_id="fraud-analyst-1",
                actor_role="fraud_analyst",
                merchant_id="M-20431",
                reason="Escalate payout hold during ring investigation.",
                expected_impact="Temporarily pauses daily settlement payouts for M-20431.",
                rollback_plan="Release merchant payout hold after ring reconciliation.",
            ),
            now_iso=BEFORE_DUE,
        )
        assert hold_req.status == "proposed"
        assert hold_req.approval_stage == "awaiting_approval"
        assert hold_req.target == "M-20431"
        assert hold_req.requires_fraud_signoff is False
        assert hold_req.requires_second_approver is False

        # dispute_analyst and fraud_analyst cannot approve payout holds (narrower risk-ops list)
        with pytest.raises(ApprovalPermissionError):
            service.approve_action(
                hold_req.action_id,
                ApproveActionRequest(actor_id="dispute-1", actor_role="dispute_analyst"),
                now_iso=BEFORE_DUE,
            )
        with pytest.raises(ApprovalPermissionError):
            service.approve_action(
                hold_req.action_id,
                ApproveActionRequest(actor_id="fraud-analyst-2", actor_role="fraud_analyst"),
                now_iso=BEFORE_DUE,
            )

        # compliance_officer approves -> approved -> separate execute -> verify -> reverse
        approved = service.approve_action(
            hold_req.action_id,
            ApproveActionRequest(actor_id="comp-1", actor_role="compliance_officer"),
            now_iso=BEFORE_DUE,
        )
        assert approved.status == "approved"
        assert approved.approved_by == "comp-1"
        merchant_before = repo.get_merchant_profile("M-20431")
        assert merchant_before is not None and merchant_before.payout_hold_active is False

        executed = service.execute_approval(
            hold_req.action_id,
            ExecuteApprovalRequest(actor_id="comp-1", actor_role="compliance_officer"),
            now_iso=BEFORE_DUE,
        )
        assert executed.status == "executed"
        merchant_after = repo.get_merchant_profile("M-20431")
        assert merchant_after is not None and merchant_after.payout_hold_active is True

        verified = service.verify_execution(
            hold_req.action_id,
            VerifyActionRequest(actor_id="fraud-lead-1", actor_role="fraud_lead"),
            now_iso=BEFORE_DUE,
        )
        assert verified.status == "verified"
        assert verified.verification_result["observed_payout_hold_active"] is True

        reversed_rec = service.reverse_action(
            hold_req.action_id,
            ReverseActionRequest(
                actor_id="comp-1",
                actor_role="compliance_officer",
                reversal_reason="Merchant completed KYC and delivery verification.",
            ),
            now_iso=BEFORE_DUE,
        )
        assert reversed_rec.status == "reversed"
        merchant_restored = repo.get_merchant_profile("M-20431")
        assert merchant_restored is not None and merchant_restored.payout_hold_active is False
    finally:
        conn.close()


def test_dual_approval_without_fraud_signoff_and_self_approval_guards(tmp_path: Path) -> None:
    conn, repo = _setup_repo(tmp_path, scored=False)
    try:
        service = ApprovalService(repo)
        # Non-ring >20,000 INR representment: proposed(awaiting_approval -> awaiting_second_approval) -> approved
        created = service.request_action(
            _rep_request(evidence_verification=_valid_ev_0412()),
            now_iso=BEFORE_DUE,
        )
        assert created.status == "proposed"
        assert created.approval_stage == "awaiting_approval"
        assert created.requires_second_approver is True

        # Requester cannot self-approve
        with pytest.raises(SelfApprovalError):
            service.approve_action(
                created.action_id,
                ApproveActionRequest(actor_id="dispute-analyst-1", actor_role="dispute_analyst"),
                now_iso=BEFORE_DUE,
            )

        first = service.approve_action(
            created.action_id,
            ApproveActionRequest(actor_id="dispute-2", actor_role="dispute_analyst"),
            now_iso=BEFORE_DUE,
        )
        assert first.status == "proposed"
        assert first.approval_stage == "awaiting_second_approval"
        assert first.approved_by == "dispute-2"

        # Primary approver cannot act as second approver
        with pytest.raises(SelfApprovalError):
            service.approve_action(
                created.action_id,
                ApproveActionRequest(actor_id="dispute-2", actor_role="dispute_analyst"),
                now_iso=BEFORE_DUE,
            )

        second = service.approve_action(
            created.action_id,
            ApproveActionRequest(actor_id="comp-1", actor_role="compliance_officer"),
            now_iso=BEFORE_DUE,
        )
        assert second.status == "approved"
        assert second.approval_stage == "approved"
        assert second.second_approver_by == "comp-1"
    finally:
        conn.close()


def test_idempotency_rejection_and_atomic_rollback_on_execution_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn, repo = _setup_repo(tmp_path, scored=True)
    try:
        service = ApprovalService(repo)
        req = CreateApprovalRequest(
            action_type="hold_merchant_payout",
            actor_id="fraud-lead-1",
            actor_role="fraud_lead",
            merchant_id="M-20431",
            reason="Hold payout",
            expected_impact="Pauses payouts for M-20431",
            rollback_plan="Release payout hold",
            idempotency_key="hold-m20431-1",
        )
        first = service.request_action(req, now_iso=BEFORE_DUE)
        duplicate = service.request_action(req, now_iso=BEFORE_DUE)
        assert duplicate.action_id == first.action_id

        with pytest.raises(ApprovalConflictError):
            service.request_action(
                req.model_copy(update={"merchant_id": "M-20977"}),
                now_iso=BEFORE_DUE,
            )

        # Reject path
        rejected = service.reject_action(
            first.action_id,
            RejectApprovalRequest(
                actor_id="comp-1",
                actor_role="compliance_officer",
                rejection_reason="Hold deferred pending merchant reconciliation.",
            ),
            now_iso=BEFORE_DUE,
        )
        assert rejected.status == "rejected"

        # Execution failure rollback test on a fresh approval
        hold2 = service.request_action(
            req.model_copy(update={"idempotency_key": "hold-m20431-2"}),
            now_iso=BEFORE_DUE,
        )
        service.approve_action(
            hold2.action_id,
            ApproveActionRequest(actor_id="comp-1", actor_role="compliance_officer"),
            now_iso=BEFORE_DUE,
        )

        def _boom(*_args, **_kwargs):
            repo.update_merchant_payout_hold("M-20431", payout_hold_active=True, commit=False)
            raise RuntimeError("Simulated settlement gateway timeout")

        monkeypatch.setattr("app.approvals.service.execute_action_simulator", _boom)
        with pytest.raises(RuntimeError, match="Simulated settlement gateway timeout"):
            service.execute_approval(
                hold2.action_id,
                ExecuteApprovalRequest(actor_id="comp-1", actor_role="compliance_officer"),
                now_iso=BEFORE_DUE,
            )

        merchant = repo.get_merchant_profile("M-20431")
        assert merchant is not None and merchant.payout_hold_active is False
        failed = service.get_approval(hold2.action_id)
        assert failed.status == "failed"
    finally:
        conn.close()


def test_audited_token_unmasking_rbac_and_zero_clear_pii_in_operational_db(tmp_path: Path) -> None:
    conn, repo = _setup_repo(tmp_path, scored=True)
    vault = TokenVault(tmp_path / "vault.db")
    try:
        card_token, _, _ = vault.tokenise_pan("4532 0188 7721 4417")
        person_token = vault.tokenise_person("Rahul Kumar")
        service = ApprovalService(repo, vault=vault)

        for role in ("fraud_analyst", "dispute_analyst", "readonly_viewer", "service_copilot"):
            with pytest.raises(ApprovalPermissionError):
                service.unmask_token(
                    UnmaskTokenRequest(
                        token=card_token,
                        actor_id=f"user-{role}",
                        actor_role=role,
                        reason="Need to verify customer card",
                        case_id="CASE-R03",
                    )
                )

        res_lead = service.unmask_token(
            UnmaskTokenRequest(
                token=card_token,
                actor_id="fraud-lead-1",
                actor_role="fraud_lead",
                reason="Verify network representment PAN match.",
                dispute_id="CB-77812",
            )
        )
        assert res_lead.clear_value == "4532018877214417"

        res_comp = service.unmask_token(
            UnmaskTokenRequest(
                token=person_token,
                actor_id="comp-1",
                actor_role="compliance_officer",
                reason="Compliance escalation audit.",
                case_id="CASE-R03",
            )
        )
        assert res_comp.clear_value == "rahul kumar"

        with pytest.raises(ApprovalNotFoundError):
            service.unmask_token(
                UnmaskTokenRequest(
                    token="TKN-MISSING",
                    actor_id="fraud-lead-1",
                    actor_role="fraud_lead",
                    reason="Lookup test",
                )
            )

        payloads: list[str] = []
        for table in ("approvals", "audit_logs", "chargebacks", "merchant_profiles"):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            payloads.extend(" ".join(str(cell) for cell in tuple(row)) for row in rows)
        assert_no_leaks(payloads, forbidden_values=_FORBIDDEN_RAW_VALUES)
    finally:
        vault.close()
        conn.close()


def test_legacy_approvals_table_migration_preserves_rows_and_backfills_pdf_fields(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy.db"
    conn = connect_db(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE approvals (
                approval_id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL DEFAULT '',
                dispute_id TEXT NOT NULL DEFAULT '',
                action_type TEXT NOT NULL,
                amount_inr REAL NOT NULL DEFAULT 0.0,
                currency TEXT NOT NULL DEFAULT 'INR',
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL CHECK (
                    status IN (
                        'pending_fraud_signoff',
                        'pending_second_approval',
                        'approved',
                        'rejected',
                        'executed',
                        'failed'
                    )
                ),
                requires_fraud_signoff INTEGER NOT NULL DEFAULT 0,
                requires_second_approver INTEGER NOT NULL DEFAULT 0,
                requested_by TEXT NOT NULL,
                requested_role TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                fraud_signoff_by TEXT NOT NULL DEFAULT '',
                fraud_signoff_role TEXT NOT NULL DEFAULT '',
                fraud_signoff_at TEXT NOT NULL DEFAULT '',
                second_approver_by TEXT NOT NULL DEFAULT '',
                second_approver_role TEXT NOT NULL DEFAULT '',
                second_approver_at TEXT NOT NULL DEFAULT '',
                rejected_by TEXT NOT NULL DEFAULT '',
                rejected_role TEXT NOT NULL DEFAULT '',
                rejected_at TEXT NOT NULL DEFAULT '',
                rejection_reason TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT UNIQUE,
                executed_at TEXT NOT NULL DEFAULT '',
                execution_result_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO approvals (
                approval_id, dispute_id, action_type, amount_inr, status, requested_by,
                requested_role, requested_at, created_at, updated_at
            ) VALUES (
                'APR-LEGACY1', 'CB-77812', 'submit_representment', 24000.0, 'pending_fraud_signoff',
                'user-1', 'dispute_analyst', '2026-11-20T00:00:00Z',
                '2026-11-20T00:00:00Z', '2026-11-20T00:00:00Z'
            )
            """
        )
        conn.commit()

        init_operational_schema(conn)
        repo = OperationalRepository(conn)
        migrated = repo.get_approval("APR-LEGACY1")
        assert migrated is not None
        assert migrated.status == "proposed"
        assert migrated.approval_stage == "awaiting_fraud_signoff"
        assert migrated.target == "CB-77812"
        assert migrated.amount == Decimal("24000.00")

        new_uuid = str(uuid.uuid4())
        repo.create_approval(
            ApprovalRecord(
                approval_id=new_uuid,
                action_id=new_uuid,
                target="M-20431",
                action_type="hold_merchant_payout",
                amount=Decimal("0.00"),
                status="verified",
                approval_stage="verified",
                requested_by="user-2",
                requested_role="fraud_analyst",
                requested_at="2026-11-21T00:00:00Z",
                created_at="2026-11-21T00:00:00Z",
                updated_at="2026-11-21T00:00:00Z",
            )
        )
        loaded = repo.get_approval(new_uuid)
        assert loaded is not None and loaded.status == "verified"
    finally:
        conn.close()
