"""RBAC-enforced cases, normalized entity links, ring registry, and lifecycle events."""

import json
import sqlite3
from typing import TYPE_CHECKING

from app.store.models import (
    CaseDetail,
    CaseEntity,
    CaseLifecycleEventRecord,
    CaseRecord,
    CaseRelationship,
    RingRegistryRecord,
)
from app.store.repository.base import (
    AccessDeniedError,
    can_access_restricted,
    row_to_case,
    row_to_chargeback,
    row_to_lifecycle_event,
    row_to_ring_registry,
    row_to_transaction,
    utc_now_iso,
)

if TYPE_CHECKING:
    from app.store.models import AuditLogRecord, DocumentRecord


class CasesRepositoryMixin:
    """Repository methods for cases, entity graphs, ring registry, and case lifecycle."""

    _conn: sqlite3.Connection

    if TYPE_CHECKING:

        def list_documents(
            self,
            *,
            actor_role: str,
            doc_type: str | None = None,
            case_id: str | None = None,
            merchant_id: str | None = None,
            reason_code: str | None = None,
            payment_method: str | None = None,
        ) -> list[DocumentRecord]: ...

        def append_audit_log(
            self,
            *,
            event_type: str,
            source: str,
            detail: str,
            actor_id: str = "system",
            actor_role: str = "system",
            severity: str = "INFO",
            target_id: str = "",
            metadata: dict[str, object] | None = None,
            event_id: str | None = None,
            ts_utc: str | None = None,
            commit: bool = True,
        ) -> AuditLogRecord: ...

    def list_cases(self, *, actor_role: str) -> list[CaseRecord]:
        if can_access_restricted(actor_role):
            rows = self._conn.execute(
                "SELECT * FROM cases ORDER BY updated_at DESC, case_id ASC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM cases WHERE restricted = 0 ORDER BY updated_at DESC, case_id ASC"
            ).fetchall()
        return [row_to_case(row) for row in rows]

    def get_case_detail(
        self,
        case_id: str,
        *,
        actor_role: str,
        actor_id: str = "unknown",
    ) -> CaseDetail | None:
        row = self._conn.execute(
            "SELECT * FROM cases WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        if not row:
            return None
        case = row_to_case(row)
        if case.restricted and not can_access_restricted(actor_role):
            self.append_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                event_type="ACCESS_DENIED",
                severity="MEDIUM",
                source="store.get_case_detail",
                target_id=case_id,
                detail=f"Role '{actor_role}' denied access to restricted case '{case_id}'.",
            )
            raise AccessDeniedError(f"Role '{actor_role}' cannot access restricted case {case_id}.")

        txn_rows = self._conn.execute(
            """
            SELECT t.*
            FROM transactions t
            JOIN case_transactions ct ON ct.txn_id = t.txn_id
            WHERE ct.case_id = ?
            ORDER BY t.timestamp_utc ASC, t.txn_id ASC
            """,
            (case_id,),
        ).fetchall()

        entity_rows = self._conn.execute(
            "SELECT * FROM case_entities WHERE case_id = ? ORDER BY entity_type, entity_id",
            (case_id,),
        ).fetchall()

        rel_rows = self._conn.execute(
            "SELECT * FROM case_relationships WHERE case_id = ? ORDER BY src_type, src_id, relation",
            (case_id,),
        ).fetchall()

        cb_rows = self._conn.execute(
            """
            SELECT c.*
            FROM chargebacks c
            JOIN case_transactions ct ON ct.txn_id = c.txn_id
            WHERE ct.case_id = ?
            ORDER BY c.received_at DESC
            """,
            (case_id,),
        ).fetchall()

        docs = self.list_documents(actor_role=actor_role, case_id=case_id)

        return CaseDetail(
            case=case,
            transactions=[row_to_transaction(r) for r in txn_rows],
            entities=[
                CaseEntity(
                    case_id=str(r["case_id"]),
                    entity_type=r["entity_type"],
                    entity_id=str(r["entity_id"]),
                    label=str(r["label"]),
                    risk_flag=bool(r["risk_flag"]),
                )
                for r in entity_rows
            ],
            relationships=[
                CaseRelationship(
                    case_id=str(r["case_id"]),
                    src_type=str(r["src_type"]),
                    src_id=str(r["src_id"]),
                    relation=str(r["relation"]),
                    dst_type=str(r["dst_type"]),
                    dst_id=str(r["dst_id"]),
                    weight=float(r["weight"]),
                    evidence=str(r["evidence"]),
                )
                for r in rel_rows
            ],
            chargebacks=[row_to_chargeback(r) for r in cb_rows],
            documents=docs,
        )

    def list_similar_cases(
        self,
        case_id: str,
        *,
        actor_role: str,
        limit: int = 5,
    ) -> list[CaseRecord]:
        """Return cases sharing entities with case_id, enforcing RBAC visibility."""
        clauses = ["c.case_id != ?"]
        if not can_access_restricted(actor_role):
            clauses.append("c.restricted = 0")
        where = " AND ".join(clauses)
        rows = self._conn.execute(
            f"""
            SELECT DISTINCT c.*
            FROM cases c
            JOIN case_entities ce_other ON ce_other.case_id = c.case_id
            JOIN case_entities ce_self
                ON ce_self.entity_type = ce_other.entity_type
               AND ce_self.entity_id = ce_other.entity_id
            WHERE ce_self.case_id = ? AND {where}
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            (case_id, case_id, limit),
        ).fetchall()
        return [row_to_case(row) for row in rows]

    def update_case_risk(
        self,
        case_id: str,
        *,
        risk_score: float,
        summary: str | None = None,
        commit: bool = True,
    ) -> None:
        now = utc_now_iso()
        if summary is not None:
            self._conn.execute(
                "UPDATE cases SET risk_score = ?, summary = ?, updated_at = ? WHERE case_id = ?",
                (risk_score, summary, now, case_id),
            )
        else:
            self._conn.execute(
                "UPDATE cases SET risk_score = ?, updated_at = ? WHERE case_id = ?",
                (risk_score, now, case_id),
            )
        if commit:
            self._conn.commit()

    def list_operational_ring_cases(
        self,
        *,
        include_merged: bool = False,
    ) -> list[RingRegistryRecord]:
        """Return operational (non-ground-truth) ring cases for reconciliation.

        Includes both registered ring_registry entries and neutral pre-existing
        operational cases. Never returns origin='ground_truth_seed' cases.
        """
        reg_rows = self._conn.execute(
            """
            SELECT rr.*
            FROM ring_registry rr
            JOIN cases c ON c.case_id = rr.case_id
            WHERE c.origin != 'ground_truth_seed'
            ORDER BY rr.created_at ASC, rr.case_id ASC
            """
        ).fetchall()
        records_by_case: dict[str, RingRegistryRecord] = {}
        for row in reg_rows:
            rec = row_to_ring_registry(row)
            if include_merged or rec.lifecycle_status != "merged":
                records_by_case[rec.case_id] = rec

        unregistered_rows = self._conn.execute(
            """
            SELECT c.*
            FROM cases c
            LEFT JOIN ring_registry rr ON rr.case_id = c.case_id
            WHERE c.origin != 'ground_truth_seed'
              AND rr.case_id IS NULL
            ORDER BY c.created_at ASC, c.case_id ASC
            """
        ).fetchall()
        for row in unregistered_rows:
            cid = str(row["case_id"])
            txn_rows = self._conn.execute(
                "SELECT txn_id FROM case_transactions WHERE case_id = ? ORDER BY txn_id ASC",
                (cid,),
            ).fetchall()
            member_txns = [str(r["txn_id"]) for r in txn_rows]
            if not member_txns:
                continue
            hub_rows = self._conn.execute(
                """
                SELECT entity_type, entity_id
                FROM case_entities
                WHERE case_id = ?
                  AND entity_type IN ('device', 'subnet', 'card', 'upi', 'wallet')
                ORDER BY entity_type ASC, entity_id ASC
                """,
                (cid,),
            ).fetchall()
            shared_hubs = [f"{r['entity_type']}:{r['entity_id']}" for r in hub_rows]
            records_by_case[cid] = RingRegistryRecord(
                case_id=cid,
                ring_id=str(row["ring_id"]) or cid,
                ring_fingerprint=str(row["ring_id"]) or cid,
                fingerprint_version=1,
                anchor_txn_id=str(row["primary_txn_id"]) or member_txns[0],
                canonical_case_id=cid,
                lifecycle_status="active",
                member_txns=member_txns,
                shared_hubs=shared_hubs,
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
            )
        return list(records_by_case.values())

    def list_ring_registry(self) -> list[RingRegistryRecord]:
        rows = self._conn.execute(
            "SELECT * FROM ring_registry ORDER BY created_at ASC, case_id ASC"
        ).fetchall()
        return [row_to_ring_registry(row) for row in rows]

    def list_case_lifecycle_events(
        self,
        *,
        case_id: str | None = None,
    ) -> list[CaseLifecycleEventRecord]:
        if case_id:
            rows = self._conn.execute(
                "SELECT * FROM case_lifecycle_events WHERE case_id = ? ORDER BY ts_utc ASC",
                (case_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM case_lifecycle_events ORDER BY ts_utc ASC"
            ).fetchall()
        return [row_to_lifecycle_event(row) for row in rows]

    def upsert_operational_ring_case(
        self,
        *,
        case_id: str,
        title: str,
        case_type: str,
        ring_id: str,
        primary_txn_id: str,
        dispute_id: str,
        status: str,
        risk_score: float,
        summary: str,
        transactions_with_roles: list[tuple[str, str]],
        entities: list[CaseEntity],
        relationships: list[CaseRelationship],
        registry: RingRegistryRecord,
        sync_transactions: bool = False,
        commit: bool = True,
    ) -> None:
        """Idempotently persist an operational ring case, its graph rows, and ring_registry."""
        now = registry.updated_at or utc_now_iso()
        self._conn.execute(
            """
            INSERT INTO cases (
                case_id, title, case_type, ring_id, primary_txn_id, dispute_id,
                status, risk_score, summary, restricted, origin, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'operational', ?, ?)
            ON CONFLICT(case_id) DO UPDATE SET
                title = excluded.title,
                case_type = excluded.case_type,
                ring_id = excluded.ring_id,
                primary_txn_id = excluded.primary_txn_id,
                dispute_id = excluded.dispute_id,
                status = excluded.status,
                risk_score = excluded.risk_score,
                summary = excluded.summary,
                updated_at = excluded.updated_at
            """,
            (
                case_id,
                title,
                case_type,
                ring_id,
                primary_txn_id,
                dispute_id,
                status,
                risk_score,
                summary,
                registry.created_at or now,
                now,
            ),
        )
        if sync_transactions:
            keep_ids = {txn_id for txn_id, _ in transactions_with_roles}
            if keep_ids:
                placeholders = ", ".join("?" for _ in keep_ids)
                self._conn.execute(
                    f"DELETE FROM case_transactions WHERE case_id = ? AND txn_id NOT IN ({placeholders})",
                    (case_id, *sorted(keep_ids)),
                )
            else:
                self._conn.execute(
                    "DELETE FROM case_transactions WHERE case_id = ?",
                    (case_id,),
                )
            self._conn.execute("DELETE FROM case_entities WHERE case_id = ?", (case_id,))
            self._conn.execute("DELETE FROM case_relationships WHERE case_id = ?", (case_id,))

        for txn_id, role_in_case in transactions_with_roles:
            self._conn.execute(
                """
                INSERT INTO case_transactions (case_id, txn_id, role_in_case)
                VALUES (?, ?, ?)
                ON CONFLICT(case_id, txn_id) DO UPDATE SET
                    role_in_case = excluded.role_in_case
                """,
                (case_id, txn_id, role_in_case),
            )
        for ent in entities:
            self._conn.execute(
                """
                INSERT INTO case_entities (case_id, entity_type, entity_id, label, risk_flag)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(case_id, entity_type, entity_id) DO UPDATE SET
                    label = excluded.label,
                    risk_flag = excluded.risk_flag
                """,
                (case_id, ent.entity_type, ent.entity_id, ent.label, int(ent.risk_flag)),
            )
        for rel in relationships:
            self._conn.execute(
                """
                INSERT INTO case_relationships (
                    case_id, src_type, src_id, relation, dst_type, dst_id, weight, evidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(case_id, src_type, src_id, relation, dst_type, dst_id)
                DO UPDATE SET
                    weight = excluded.weight,
                    evidence = excluded.evidence
                """,
                (
                    case_id,
                    rel.src_type,
                    rel.src_id,
                    rel.relation,
                    rel.dst_type,
                    rel.dst_id,
                    rel.weight,
                    rel.evidence,
                ),
            )
        self._conn.execute(
            """
            INSERT INTO ring_registry (
                case_id, ring_id, ring_fingerprint, fingerprint_version,
                anchor_txn_id, canonical_case_id, lifecycle_status,
                member_txns_json, shared_hubs_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(case_id) DO UPDATE SET
                ring_id = excluded.ring_id,
                ring_fingerprint = excluded.ring_fingerprint,
                fingerprint_version = excluded.fingerprint_version,
                anchor_txn_id = excluded.anchor_txn_id,
                canonical_case_id = excluded.canonical_case_id,
                lifecycle_status = excluded.lifecycle_status,
                member_txns_json = excluded.member_txns_json,
                shared_hubs_json = excluded.shared_hubs_json,
                updated_at = excluded.updated_at
            """,
            (
                registry.case_id,
                registry.ring_id,
                registry.ring_fingerprint,
                registry.fingerprint_version,
                registry.anchor_txn_id,
                registry.canonical_case_id,
                registry.lifecycle_status,
                json.dumps(registry.member_txns),
                json.dumps(registry.shared_hubs),
                registry.created_at,
                registry.updated_at,
            ),
        )
        if commit:
            self._conn.commit()

    def mark_ring_case_merged(
        self,
        *,
        merged_case_id: str,
        canonical_case_id: str,
        updated_at: str | None = None,
        commit: bool = True,
    ) -> None:
        now = updated_at or utc_now_iso()
        self._conn.execute(
            "UPDATE cases SET status = 'merged', updated_at = ? WHERE case_id = ?",
            (now, merged_case_id),
        )
        self._conn.execute(
            """
            UPDATE ring_registry
            SET lifecycle_status = 'merged', canonical_case_id = ?, updated_at = ?
            WHERE case_id = ?
            """,
            (canonical_case_id, now, merged_case_id),
        )
        if commit:
            self._conn.commit()

    def append_case_lifecycle_event(
        self,
        record: CaseLifecycleEventRecord,
        *,
        commit: bool = True,
    ) -> None:
        self._conn.execute(
            """
            INSERT OR IGNORE INTO case_lifecycle_events (
                event_id, case_id, event_type, ring_fingerprint, fingerprint_version,
                related_case_ids_json, member_txns_json, detail, ts_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.event_id,
                record.case_id,
                record.event_type,
                record.ring_fingerprint,
                record.fingerprint_version,
                json.dumps(record.related_case_ids),
                json.dumps(record.member_txns),
                record.detail,
                record.ts_utc,
            ),
        )
        if commit:
            self._conn.commit()

    def get_operational_ring_links(
        self,
        *,
        txn_id: str = "",
        case_id: str = "",
    ) -> list[RingRegistryRecord]:
        """Return active/ambiguous operational ring_registry rows matching txn_id or case_id.

        Explicitly excludes origin='ground_truth_seed' cases and merged rings so seeded
        ground-truth labels never influence operational approval gates.
        """
        rows = self._conn.execute(
            """
            SELECT rr.*
            FROM ring_registry rr
            JOIN cases c ON c.case_id = rr.case_id
            WHERE c.origin = 'operational'
              AND c.status != 'merged'
              AND rr.lifecycle_status IN ('active', 'split', 'ambiguous_review')
            ORDER BY rr.created_at ASC, rr.case_id ASC
            """
        ).fetchall()
        matches: list[RingRegistryRecord] = []
        for row in rows:
            rec = row_to_ring_registry(row)
            if (txn_id and txn_id in rec.member_txns) or (case_id and rec.case_id == case_id):
                matches.append(rec)
        return matches

    def has_operational_ring_case_link(
        self,
        *,
        txn_id: str = "",
        case_id: str = "",
    ) -> bool:
        """Return True when txn_id or case_id belongs to an operational fraud_ring/mixed case."""
        if self.get_operational_ring_links(txn_id=txn_id, case_id=case_id):
            return True
        if case_id:
            row = self._conn.execute(
                """
                SELECT 1 FROM cases
                WHERE case_id = ?
                  AND origin = 'operational'
                  AND case_type IN ('fraud_ring', 'mixed')
                  AND status != 'merged'
                """,
                (case_id,),
            ).fetchone()
            if row is not None:
                return True
        if txn_id:
            row = self._conn.execute(
                """
                SELECT 1
                FROM case_transactions ct
                JOIN cases c ON c.case_id = ct.case_id
                WHERE ct.txn_id = ?
                  AND c.origin = 'operational'
                  AND c.case_type IN ('fraud_ring', 'mixed')
                  AND c.status != 'merged'
                """,
                (txn_id,),
            ).fetchone()
            if row is not None:
                return True
        return False

    def append_case_operational_note(
        self,
        case_id: str,
        *,
        note: str,
        status: str | None = None,
        updated_at: str | None = None,
        commit: bool = True,
    ) -> bool:
        """Update an operational case status/summary note without touching ground_truth_seed."""
        if not case_id.strip():
            return False
        row = self._conn.execute(
            "SELECT summary, status FROM cases WHERE case_id = ? AND origin = 'operational'",
            (case_id.strip(),),
        ).fetchone()
        if row is None:
            return False
        now = updated_at or utc_now_iso()
        existing_summary = str(row["summary"] or "").strip()
        new_summary = f"{existing_summary} | {note}".strip(" |") if note.strip() else existing_summary
        new_status = status if status is not None else str(row["status"])
        self._conn.execute(
            """
            UPDATE cases
            SET status = ?, summary = ?, updated_at = ?
            WHERE case_id = ? AND origin = 'operational'
            """,
            (new_status, new_summary, now, case_id.strip()),
        )
        if commit:
            self._conn.commit()
        return True
