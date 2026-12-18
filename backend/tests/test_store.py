"""Unit, RBAC, append-only audit, and zero-leakage tests for app.store."""

import sqlite3
from pathlib import Path

import pytest

from app.security.leakage import assert_no_leaks
from app.store import (
    AccessDeniedError,
    OperationalRepository,
    connect_db,
    has_fts5,
    init_operational_schema,
    seed_from_masked_dir,
)

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"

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


def _seed_temp_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "aranpay_test.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    return db_path


def test_schema_creation_and_extensions(tmp_path: Path) -> None:
    db_path = tmp_path / "schema_only.db"
    conn = connect_db(db_path)
    try:
        assert has_fts5(conn)
        init_operational_schema(conn)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        expected = {
            "transactions",
            "device_logs",
            "chargebacks",
            "merchant_profiles",
            "cases",
            "case_transactions",
            "case_entities",
            "case_relationships",
            "documents",
            "docs_fts",
            "approvals",
            "audit_logs",
            "copilot_sessions",
        }
        assert expected.issubset(tables)

        # Verify netbanking + currency support and chargeback outcome constraint.
        conn.execute(
            """
            INSERT INTO transactions (
                txn_id, timestamp_utc, amount_inr, currency, payment_method,
                customer_id, customer_token, merchant_id
            ) VALUES ('T-NB', '2026-11-10T10:00:00Z', 5000, 'INR', 'netbanking', 'CU-9', 'PS-9', 'M-1')
            """
        )
        conn.execute(
            """
            INSERT INTO chargebacks (
                dispute_id, txn_id, network, reason_code, reason_desc,
                amount_inr, currency, received_at, due_at, status, outcome
            ) VALUES (
                'CB-99', 'T-NB', 'CARDNET-X', 'RC-13.1', 'Test',
                5000, 'INR', '2026-11-11T00:00:00Z', '2026-11-20T00:00:00Z', 'closed', 'won'
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_seed_from_masked_dir_loads_normalized_case_and_is_idempotent(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    first_summary = seed_from_masked_dir(db_path, MASKED_DIR)
    second_summary = seed_from_masked_dir(db_path, MASKED_DIR)

    assert first_summary.transactions == 18
    assert first_summary.device_logs == 24
    assert first_summary.chargebacks == 4
    assert first_summary.documents == 19
    assert first_summary.cases == 4
    assert first_summary.merchant_profiles == 4
    assert first_summary.audit_logs >= 4
    assert second_summary == first_summary

    conn = connect_db(db_path)
    try:
        repo = OperationalRepository(conn)
        detail = repo.get_case_detail("CASE-R03", actor_role="fraud_analyst")
        assert detail is not None
        assert detail.case.ring_id == "R-03"
        assert len(detail.transactions) == 5
        assert len(detail.chargebacks) == 1
        assert any(e.entity_type == "device" and e.entity_id == "D-7F3A91" for e in detail.entities)
        assert any(e.entity_type == "subnet" and e.entity_id == "SN-B44F" for e in detail.entities)
        assert any(r.relation == "USED_DEVICE" for r in detail.relationships)
        assert any(r.relation == "DISPUTES_CARD" for r in detail.relationships)
    finally:
        conn.close()


def test_fts5_search_and_metadata_filters(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path)
    try:
        repo = OperationalRepository(conn)

        delivery_hits = repo.search_documents_fts("delivery proof", actor_role="dispute_analyst")
        assert delivery_hits
        assert delivery_hits[0].doc_id == "EV-0412"
        assert delivery_hits[0].bm25_score > 0

        policy_hits = repo.search_documents_fts(
            "POL-07 second approver",
            actor_role="dispute_analyst",
            doc_type="policy",
        )
        assert policy_hits
        assert policy_hits[0].doc_id == "POL-07"
        assert policy_hits[0].untrusted_data is False

        complaint_hits = repo.search_documents_fts(
            "refund right now",
            actor_role="fraud_analyst",
            merchant_id="M-20431",
            reason_code="RC-13.1",
            payment_method="card",
        )
        assert any(hit.doc_id == "complaint_CB-77812" and hit.untrusted_data for hit in complaint_hits)

        # Date range excluding Nov 18 complaint
        filtered = repo.search_documents_fts(
            "refund",
            actor_role="fraud_analyst",
            date_to="2026-11-15",
        )
        assert all(hit.doc_id != "complaint_CB-77812" for hit in filtered)
    finally:
        conn.close()


def test_rbac_blocks_restricted_documents_and_cases_for_unentitled_roles(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path)
    try:
        repo = OperationalRepository(conn)

        # Seed a restricted case sharing an entity with CASE-R03 to test similar-case RBAC too.
        conn.execute(
            """
            INSERT INTO cases (
                case_id, title, case_type, ring_id, primary_txn_id, dispute_id,
                status, risk_score, summary, restricted, created_at, updated_at
            ) VALUES (
                'CASE-SECRET', 'Restricted Case', 'fraud_ring', 'R-03', 'T1', '',
                'open', 0.99, 'Restricted summary', 1,
                '2026-11-20T00:00:00Z', '2026-11-20T00:00:00Z'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO case_entities (case_id, entity_type, entity_id, label, risk_flag)
            VALUES ('CASE-SECRET', 'device', 'D-7F3A91', 'D-7F3A91', 1)
            """
        )
        conn.commit()

        for role in ("fraud_analyst", "dispute_analyst", "readonly_viewer", "service_copilot"):
            assert all(
                doc.doc_id != "DOC-INT-R03" for doc in repo.list_documents(actor_role=role)
            )
            assert all(
                hit.doc_id != "DOC-INT-R03"
                for hit in repo.search_documents_fts("INTERNAL FRAUD LEAD NOTE", actor_role=role)
            )
            detail = repo.get_case_detail("CASE-R03", actor_role=role)
            assert detail is not None
            assert all(doc.doc_id != "DOC-INT-R03" for doc in detail.documents)

            assert all(c.case_id != "CASE-SECRET" for c in repo.list_cases(actor_role=role))
            assert all(
                c.case_id != "CASE-SECRET"
                for c in repo.list_similar_cases("CASE-R03", actor_role=role)
            )

            with pytest.raises(AccessDeniedError):
                repo.get_document("DOC-INT-R03", actor_role=role, actor_id="user-1")
            with pytest.raises(AccessDeniedError):
                repo.get_case_detail("CASE-SECRET", actor_role=role, actor_id="user-1")

        # Denied accesses are logged in audit_logs.
        denied_logs = repo.list_audit_logs(event_type="ACCESS_DENIED")
        assert len(denied_logs) >= 2

        # Entitled roles can retrieve restricted documents & cases.
        for role in ("fraud_lead", "compliance_officer"):
            doc = repo.get_document("DOC-INT-R03", actor_role=role, actor_id="lead-1")
            assert doc is not None and doc.restricted is True
            hits = repo.search_documents_fts("INTERNAL FRAUD LEAD NOTE", actor_role=role)
            assert any(hit.doc_id == "DOC-INT-R03" for hit in hits)
            similar = repo.list_similar_cases("CASE-R03", actor_role=role)
            assert any(c.case_id == "CASE-SECRET" for c in similar)
    finally:
        conn.close()


def test_audit_logs_are_append_only(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path)
    try:
        repo = OperationalRepository(conn)
        logs = repo.list_audit_logs()
        assert len(logs) >= 2
        event_id = logs[0].event_id

        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute(
                "UPDATE audit_logs SET detail = 'tampered' WHERE event_id = ?",
                (event_id,),
            )

        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM audit_logs WHERE event_id = ?", (event_id,))
    finally:
        conn.close()


def test_vector_toggle_keeps_fts5_and_operational_store_working(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path)
    try:
        repo = OperationalRepository(conn, vector_enabled=False)
        assert repo.is_vector_available() is False
        assert len(repo.list_transactions()) == 18
        hits = repo.search_documents_fts("delivery proof", actor_role="fraud_analyst")
        assert any(hit.doc_id == "EV-0412" for hit in hits)
    finally:
        conn.close()


def test_zero_sensitive_leaks_in_seeded_aranpay_db(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path)
    try:
        payloads: list[str] = []
        for table in (
            "transactions",
            "device_logs",
            "chargebacks",
            "merchant_profiles",
            "cases",
            "case_entities",
            "case_relationships",
            "documents",
            "docs_fts",
            "audit_logs",
        ):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            payloads.extend(" ".join(str(cell) for cell in tuple(row)) for row in rows)
        assert_no_leaks(payloads, forbidden_values=_FORBIDDEN_RAW_VALUES)
    finally:
        conn.close()
