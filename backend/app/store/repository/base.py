"""Shared repository base, RBAC helpers, transaction control, and row mappers."""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal

from app.store.db import try_load_sqlite_vec
from app.store.models import (
    ApprovalRecord,
    AuditLogRecord,
    CaseLifecycleEventRecord,
    CaseRecord,
    DocumentRecord,
    RingRegistryRecord,
    StoredChargeback,
    StoredTransaction,
    TransactionScoreHistoryRecord,
)

RESTRICTED_DOC_ROLES = frozenset({"fraud_lead", "compliance_officer"})
KNOWN_ROLES = frozenset(
    {
        "fraud_analyst",
        "fraud_lead",
        "dispute_analyst",
        "compliance_officer",
        "readonly_viewer",
        "merchant_user",
        "service_copilot",
        "system",
    }
)
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_@.-]+")


class AccessDeniedError(PermissionError):
    """Raised when a caller attempts to access restricted records without entitlement."""


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def can_access_restricted(actor_role: str) -> bool:
    """Return True only when actor_role is explicitly entitled to restricted fraud records."""
    return actor_role.strip().lower() in RESTRICTED_DOC_ROLES


def sanitize_fts_query(query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(query.strip())
    if not tokens:
        return ""
    quoted = ['"' + token.replace('"', '""') + '"' for token in tokens]
    return " OR ".join(quoted)


def row_to_transaction(row: sqlite3.Row) -> StoredTransaction:
    return StoredTransaction(
        txn_id=str(row["txn_id"]),
        timestamp_utc=str(row["timestamp_utc"]),
        amount_inr=float(row["amount_inr"]),
        currency=str(row["currency"]),
        payment_method=row["payment_method"],
        card_token=str(row["card_token"]),
        bin=str(row["bin"]),
        last4=str(row["last4"]),
        payment_token=str(row["payment_token"]),
        customer_id=str(row["customer_id"]),
        customer_token=str(row["customer_token"]),
        merchant_id=str(row["merchant_id"]),
        device_id=str(row["device_id"]),
        ip_token=str(row["ip_token"]),
        subnet_token=str(row["subnet_token"]),
        fraud_score=float(row["fraud_score"]) if row["fraud_score"] is not None else None,
        reason_codes=json.loads(str(row["reason_codes_json"])),
        gt_fraud=bool(row["gt_fraud"]),
        gt_ring_id=str(row["gt_ring_id"]),
    )


def row_to_chargeback(row: sqlite3.Row) -> StoredChargeback:
    return StoredChargeback(
        dispute_id=str(row["dispute_id"]),
        txn_id=str(row["txn_id"]),
        network=str(row["network"]),
        card_token=str(row["card_token"]),
        bin=str(row["bin"]),
        last4=str(row["last4"]),
        cardholder_token=str(row["cardholder_token"]),
        reason_code=str(row["reason_code"]),
        reason_desc=str(row["reason_desc"]),
        amount_inr=float(row["amount_inr"]),
        currency=str(row["currency"]),
        received_at=str(row["received_at"]),
        due_at=str(row["due_at"]),
        status=str(row["status"]),
        outcome=row["outcome"],
        evidence_refs=json.loads(str(row["evidence_refs_json"])),
    )


def row_to_case(row: sqlite3.Row) -> CaseRecord:
    keys = row.keys()
    origin = str(row["origin"]) if "origin" in keys else "operational"
    return CaseRecord(
        case_id=str(row["case_id"]),
        title=str(row["title"]),
        case_type=row["case_type"],
        ring_id=str(row["ring_id"]),
        primary_txn_id=str(row["primary_txn_id"]),
        dispute_id=str(row["dispute_id"]),
        status=str(row["status"]),
        risk_score=float(row["risk_score"]) if row["risk_score"] is not None else None,
        summary=str(row["summary"]),
        restricted=bool(row["restricted"]),
        origin=origin,  # type: ignore[arg-type]
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def row_to_score_history(row: sqlite3.Row) -> TransactionScoreHistoryRecord:
    return TransactionScoreHistoryRecord(
        id=int(row["id"]),
        txn_id=str(row["txn_id"]),
        score_version=int(row["score_version"]),
        fraud_score=float(row["fraud_score"]),
        rule_score=float(row["rule_score"]),
        ml_baseline_score=float(row["ml_baseline_score"]),
        ml_calibrated=bool(row["ml_calibrated"]),
        model_version=str(row["model_version"]),
        reason_codes=json.loads(str(row["reason_codes_json"])),
        rescore_reason=str(row["rescore_reason"]),
        is_current=bool(row["is_current"]),
        scored_at=str(row["scored_at"]),
    )


def row_to_ring_registry(row: sqlite3.Row) -> RingRegistryRecord:
    return RingRegistryRecord(
        case_id=str(row["case_id"]),
        ring_id=str(row["ring_id"]),
        ring_fingerprint=str(row["ring_fingerprint"]),
        fingerprint_version=int(row["fingerprint_version"]),
        anchor_txn_id=str(row["anchor_txn_id"]),
        canonical_case_id=str(row["canonical_case_id"]),
        lifecycle_status=row["lifecycle_status"],
        member_txns=json.loads(str(row["member_txns_json"])),
        shared_hubs=json.loads(str(row["shared_hubs_json"])),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def row_to_lifecycle_event(row: sqlite3.Row) -> CaseLifecycleEventRecord:
    return CaseLifecycleEventRecord(
        event_id=str(row["event_id"]),
        case_id=str(row["case_id"]),
        event_type=row["event_type"],
        ring_fingerprint=str(row["ring_fingerprint"]),
        fingerprint_version=int(row["fingerprint_version"]),
        related_case_ids=json.loads(str(row["related_case_ids_json"])),
        member_txns=json.loads(str(row["member_txns_json"])),
        detail=str(row["detail"]),
        ts_utc=str(row["ts_utc"]),
    )


def row_to_document(row: sqlite3.Row) -> DocumentRecord:
    return DocumentRecord(
        doc_id=str(row["doc_id"]),
        doc_type=row["doc_type"],
        title=str(row["title"]),
        source_path=str(row["source_path"]),
        extraction_method=row["extraction_method"],
        text=str(row["text"]),
        merchant_id=str(row["merchant_id"]),
        reason_code=str(row["reason_code"]),
        payment_method=str(row["payment_method"]),
        doc_date=str(row["doc_date"]),
        case_id=str(row["case_id"]),
        untrusted_data=bool(row["untrusted_data"]),
        restricted=bool(row["restricted"]),
        metadata=json.loads(str(row["metadata_json"])),
    )


def row_to_approval(row: sqlite3.Row) -> ApprovalRecord:
    keys = row.keys()
    raw_amount = row["amount"] if "amount" in keys else None
    amount_dec = (
        Decimal(str(raw_amount)).quantize(Decimal("0.01"))
        if raw_amount not in (None, "")
        else Decimal(str(row["amount_inr"])).quantize(Decimal("0.01"))
    )
    approval_id = str(row["approval_id"])
    action_id = str(row["action_id"]) if "action_id" in keys and row["action_id"] else approval_id
    return ApprovalRecord(
        approval_id=approval_id,
        action_id=action_id,
        case_id=str(row["case_id"]),
        dispute_id=str(row["dispute_id"]),
        target=str(row["target"]) if "target" in keys else "",
        action_type=str(row["action_type"]),
        amount=amount_dec,
        amount_inr=float(row["amount_inr"]),
        currency=str(row["currency"]),
        reason=str(row["reason"]) if "reason" in keys else "",
        evidence=str(row["evidence"]) if "evidence" in keys else "",
        expected_impact=str(row["expected_impact"]) if "expected_impact" in keys else "",
        rollback_plan=str(row["rollback_plan"]) if "rollback_plan" in keys else "",
        payload=json.loads(str(row["payload_json"])),
        status=row["status"],
        approval_stage=row["approval_stage"] if "approval_stage" in keys else "awaiting_approval",
        requires_fraud_signoff=bool(row["requires_fraud_signoff"]),
        requires_second_approver=bool(row["requires_second_approver"]),
        requested_by=str(row["requested_by"]),
        requested_role=str(row["requested_role"]),
        requested_at=str(row["requested_at"]),
        fraud_signoff_by=str(row["fraud_signoff_by"]),
        fraud_signoff_role=str(row["fraud_signoff_role"]),
        fraud_signoff_at=str(row["fraud_signoff_at"]),
        approved_by=str(row["approved_by"]) if "approved_by" in keys else "",
        approved_role=str(row["approved_role"]) if "approved_role" in keys else "",
        approved_at=str(row["approved_at"]) if "approved_at" in keys else "",
        second_approver_by=str(row["second_approver_by"]),
        second_approver_role=str(row["second_approver_role"]),
        second_approver_at=str(row["second_approver_at"]),
        rejected_by=str(row["rejected_by"]),
        rejected_role=str(row["rejected_role"]),
        rejected_at=str(row["rejected_at"]),
        rejection_reason=str(row["rejection_reason"]),
        idempotency_key=str(row["idempotency_key"]) if row["idempotency_key"] else None,
        executed_at=str(row["executed_at"]),
        execution_result=json.loads(str(row["execution_result_json"])),
        verified_by=str(row["verified_by"]) if "verified_by" in keys else "",
        verified_role=str(row["verified_role"]) if "verified_role" in keys else "",
        verified_at=str(row["verified_at"]) if "verified_at" in keys else "",
        verification_result=json.loads(str(row["verification_result_json"]))
        if "verification_result_json" in keys and row["verification_result_json"]
        else {},
        reversed_by=str(row["reversed_by"]) if "reversed_by" in keys else "",
        reversed_role=str(row["reversed_role"]) if "reversed_role" in keys else "",
        reversed_at=str(row["reversed_at"]) if "reversed_at" in keys else "",
        reversal_reason=str(row["reversal_reason"]) if "reversal_reason" in keys else "",
        reversal_result=json.loads(str(row["reversal_result_json"]))
        if "reversal_result_json" in keys and row["reversal_result_json"]
        else {},
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def row_to_audit_log(row: sqlite3.Row) -> AuditLogRecord:
    return AuditLogRecord(
        event_id=str(row["event_id"]),
        ts_utc=str(row["ts_utc"]),
        actor_id=str(row["actor_id"]),
        actor_role=str(row["actor_role"]),
        event_type=str(row["event_type"]),
        severity=row["severity"],
        source=str(row["source"]),
        target_id=str(row["target_id"]),
        detail=str(row["detail"]),
        metadata=json.loads(str(row["metadata_json"])),
    )


class BaseRepository:
    """Connection lifecycle, vector toggle, and atomic transaction control."""

    def __init__(self, conn: sqlite3.Connection, *, vector_enabled: bool = True) -> None:
        self._conn = conn
        self._vector_enabled = vector_enabled

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    @property
    def vector_enabled(self) -> bool:
        return self._vector_enabled

    def set_vector_enabled(self, enabled: bool) -> None:
        """Toggle vector search availability independently of SQLite/FTS5."""
        self._vector_enabled = enabled

    def is_vector_available(self) -> bool:
        """Return True only when vector search is enabled and sqlite-vec can load."""
        if not self._vector_enabled:
            return False
        return try_load_sqlite_vec(self._conn)

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[None]:
        """Execute multiple repository mutations within one atomic SQLite transaction."""
        started_tx = not self._conn.in_transaction
        if started_tx:
            self._conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        try:
            yield
        except Exception:
            if started_tx and self._conn.in_transaction:
                self._conn.rollback()
            raise
        else:
            if started_tx:
                self._conn.commit()
