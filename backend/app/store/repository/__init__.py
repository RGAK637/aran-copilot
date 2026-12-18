"""RBAC-enforced operational SQLite repository package for AranPay."""

from app.store.models import CaseLifecycleEventRecord
from app.store.repository.base import (
    KNOWN_ROLES,
    RESTRICTED_DOC_ROLES,
    AccessDeniedError,
    BaseRepository,
    can_access_restricted,
    utc_now_iso,
)
from app.store.repository.cases import CasesRepositoryMixin
from app.store.repository.documents import DocumentsRepositoryMixin
from app.store.repository.governance import ConcurrentTransitionError, GovernanceRepositoryMixin
from app.store.repository.transactions import TransactionsRepositoryMixin


class OperationalRepository(
    TransactionsRepositoryMixin,
    CasesRepositoryMixin,
    DocumentsRepositoryMixin,
    GovernanceRepositoryMixin,
    BaseRepository,
):
    """Typed, RBAC-aware data access layer over data/aranpay.db."""

    def persist_scoring_run(
        self,
        *,
        score_entries: list[dict[str, object]],
        ring_upserts: list[dict[str, object]],
        merged_cases: list[tuple[str, str, str]],
        lifecycle_events: list[CaseLifecycleEventRecord],
        audit_events: list[dict[str, object]],
    ) -> None:
        """Atomically persist transaction scores, ring cases, lifecycle events, and audit logs."""
        with self.transaction():
            for entry in score_entries:
                self.record_transaction_score_version(
                    txn_id=str(entry["txn_id"]),
                    fraud_score=float(entry["fraud_score"]),  # type: ignore[arg-type]
                    rule_score=float(entry["rule_score"]),  # type: ignore[arg-type]
                    ml_baseline_score=float(entry["ml_baseline_score"]),  # type: ignore[arg-type]
                    ml_calibrated=bool(entry["ml_calibrated"]),
                    model_version=str(entry["model_version"]),
                    reason_codes=list(entry["reason_codes"]),  # type: ignore[arg-type]
                    rescore_reason=str(entry.get("rescore_reason", "initial_scoring")),
                    scored_at=str(entry["scored_at"]) if entry.get("scored_at") else None,
                    commit=False,
                )

            for upsert in ring_upserts:
                self.upsert_operational_ring_case(
                    case_id=str(upsert["case_id"]),
                    title=str(upsert["title"]),
                    case_type=str(upsert["case_type"]),
                    ring_id=str(upsert["ring_id"]),
                    primary_txn_id=str(upsert["primary_txn_id"]),
                    dispute_id=str(upsert["dispute_id"]),
                    status=str(upsert["status"]),
                    risk_score=float(upsert["risk_score"]),  # type: ignore[arg-type]
                    summary=str(upsert["summary"]),
                    transactions_with_roles=list(upsert["transactions_with_roles"]),  # type: ignore[arg-type]
                    entities=list(upsert["entities"]),  # type: ignore[arg-type]
                    relationships=list(upsert["relationships"]),  # type: ignore[arg-type]
                    registry=upsert["registry"],  # type: ignore[arg-type]
                    sync_transactions=bool(upsert.get("sync_transactions", False)),
                    commit=False,
                )

            for merged_case_id, canonical_case_id, updated_at in merged_cases:
                self.mark_ring_case_merged(
                    merged_case_id=merged_case_id,
                    canonical_case_id=canonical_case_id,
                    updated_at=updated_at,
                    commit=False,
                )

            for ev in lifecycle_events:
                self.append_case_lifecycle_event(ev, commit=False)

            for aud in audit_events:
                self.append_audit_log(
                    event_id=str(aud["event_id"]) if aud.get("event_id") else None,
                    ts_utc=str(aud["ts_utc"]) if aud.get("ts_utc") else None,
                    actor_id=str(aud.get("actor_id", "system")),
                    actor_role=str(aud.get("actor_role", "system")),
                    event_type=str(aud["event_type"]),
                    severity=str(aud.get("severity", "INFO")),
                    source=str(aud["source"]),
                    target_id=str(aud.get("target_id", "")),
                    detail=str(aud["detail"]),
                    metadata=dict(aud.get("metadata") or {}),  # type: ignore[arg-type]
                    commit=False,
                )


__all__ = [
    "KNOWN_ROLES",
    "RESTRICTED_DOC_ROLES",
    "AccessDeniedError",
    "ConcurrentTransitionError",
    "OperationalRepository",
    "can_access_restricted",
    "utc_now_iso",
]
