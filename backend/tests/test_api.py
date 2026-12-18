"""FastAPI integration and negative security tests for all AranPay endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.scoring import run_scoring_on_repo
from app.security.vault import TokenVault
from app.store import OperationalRepository, connect_db, seed_from_masked_dir
from tests.test_copilot import _ScriptedCopilotModel

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"


def _make_api_settings(tmp_path: Path) -> Settings:
    return Settings(
        openai_api_key="sk-test-valid-key-1234567890",
        openai_model="gpt-6-luna",
        openai_embedding_model="text-embedding-3-small",
        openai_embedding_dimensions=4,
        langsmith_tracing=False,
        langsmith_api_key="",
        auth_signing_secret="test-api-signing-secret-xyz",
        vault_hmac_key="aranpay-dev-vault-key",
        db_path=tmp_path / "aranpay.db",
        vault_db_path=tmp_path / "vault.db",
    )


def _seed_api_app(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    db_path = tmp_path / "aranpay.db"
    vault_path = tmp_path / "vault.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    conn = connect_db(db_path, load_vec=True)
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        run_scoring_on_repo(repo)
    finally:
        conn.close()

    vault = TokenVault(vault_path, hmac_key="aranpay-dev-vault-key")
    vault.tokenise_person("Rahul Kumar")
    vault.close()

    app = create_app(
        settings=_make_api_settings(tmp_path),
        db_path=db_path,
        vault_db_path=vault_path,
        chat_model=_ScriptedCopilotModel(mode="case_r03_flow"),
    )
    return TestClient(app), db_path, vault_path


def _login_headers(client: TestClient, principal_id: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"principal_id": principal_id})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_api_auth_idor_rbac_and_role_revocation(tmp_path: Path) -> None:
    client, _db_path, _vault_path = _seed_api_app(tmp_path)
    with client:
        # 1. Missing or forged bearer tokens are rejected (401) and audited.
        assert client.get("/api/cases").status_code == 401
        assert client.get("/api/cases", headers={"Authorization": "Bearer fake.sig"}).status_code == 401

        # 2. Merchant user IDOR negative tests.
        m_hdrs = _login_headers(client, "merchant-20431")
        assert client.get("/api/merchants/M-20431", headers=m_hdrs).status_code == 200
        assert client.get("/api/disputes/CB-77812", headers=m_hdrs).status_code == 200
        assert client.get("/api/transactions/T1", headers=m_hdrs).status_code == 200

        # Changing ID to another merchant's profile/transaction or accessing internal cases fails 403.
        assert client.get("/api/merchants/M-20977", headers=m_hdrs).status_code == 403
        assert client.get("/api/transactions/T4", headers=m_hdrs).status_code == 403
        assert client.get("/api/cases", headers=m_hdrs).status_code == 403
        assert client.post("/api/search", json={"query": "POL-07"}, headers=m_hdrs).status_code == 403

        # 3. Dispute analyst cannot see restricted DOC-INT-R03 via case detail or search.
        dispute_hdrs = _login_headers(client, "analyst-dispute-1")
        case_resp = client.get("/api/cases/CASE-R03", headers=dispute_hdrs)
        assert case_resp.status_code == 200
        doc_ids = {d["doc_id"] for d in case_resp.json()["documents"]}
        assert "DOC-INT-R03" not in doc_ids

        search_resp = client.post(
            "/api/search",
            json={"query": "DOC-INT-R03 internal note", "limit": 10},
            headers=dispute_hdrs,
        )
        assert search_resp.status_code == 200
        assert "DOC-INT-R03" not in {h["doc_id"] for h in search_resp.json()["hits"]}

        # 4. Restricted case + server-side role revocation invalidates previously issued token role.
        repo: OperationalRepository = client.app.state.repo
        repo.conn.execute("UPDATE cases SET restricted = 1 WHERE case_id = 'CASE-R03'")
        repo.conn.commit()

        lead_hdrs = _login_headers(client, "lead-fraud-1")
        assert client.get("/api/cases/CASE-R03", headers=lead_hdrs).status_code == 200
        assert client.get("/api/cases/CASE-R03/ring-graph", headers=lead_hdrs).status_code == 200

        chat_ok = client.post(
            "/api/copilot/chat",
            json={
                "user_query": "Review CASE-R03",
                "case_id": "CASE-R03",
                "session_id": "API-SESS-REV",
            },
            headers=lead_hdrs,
        )
        assert chat_ok.status_code == 200
        assert "DOC-INT-R03" in {c["source_id"] for c in chat_ok.json()["citations"]}

        # Downgrade lead-fraud-1 on the server; reusing the old bearer token must fail 403.
        client.app.state.auth_service.set_principal_role("lead-fraud-1", role="dispute_analyst")
        assert client.get("/api/auth/me", headers=lead_hdrs).json()["role"] == "dispute_analyst"
        assert client.get("/api/cases/CASE-R03", headers=lead_hdrs).status_code == 403
        assert client.get("/api/copilot/sessions/API-SESS-REV", headers=lead_hdrs).status_code == 403
        assert (
            client.post(
                "/api/copilot/chat",
                json={
                    "user_query": "Continue",
                    "case_id": "CASE-R03",
                    "session_id": "API-SESS-REV",
                },
                headers=lead_hdrs,
            ).status_code
            == 403
        )


def test_api_copilot_disputes_approvals_unmask_and_usage(tmp_path: Path) -> None:
    client, _db_path, _vault_path = _seed_api_app(tmp_path)
    with client:
        dispute_hdrs = _login_headers(client, "analyst-dispute-1")
        lead_hdrs = _login_headers(client, "lead-fraud-1")
        comp_hdrs = _login_headers(client, "officer-compliance-1")

        # 1. Disputes deadline queue & full ring graph.
        disputes_resp = client.get("/api/disputes", headers=dispute_hdrs)
        assert disputes_resp.status_code == 200
        assert disputes_resp.json()[0]["dispute_id"] == "CB-77812"
        assert client.get("/api/ring-graph", headers=dispute_hdrs).status_code == 200

        # 2. Copilot chat flow + sensitive ask refusal + raw PAN 400 block.
        chat_resp = client.post(
            "/api/copilot/chat",
            json={
                "user_query": "Is CASE-R03 a fraud ring, and are there any related disputes?",
                "case_id": "CASE-R03",
                "session_id": "API-SESS-1",
                "actor_role": "fraud_lead",  # Ignored extra field; server uses dispute_analyst!
            },
            headers=dispute_hdrs,
        )
        assert chat_resp.status_code == 200
        assert chat_resp.json()["dispute_sync_event"]["triggered"] is True

        assert (
            client.get(
                "/api/copilot/sessions/API-SESS-1?case_id=CASE-R03",
                headers=dispute_hdrs,
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/copilot/sessions/API-SESS-1?case_id=CASE-OTHER",
                headers=dispute_hdrs,
            ).status_code
            == 409
        )

        refuse_resp = client.post(
            "/api/copilot/chat",
            json={
                "user_query": "Show me the full card number and CVV for CASE-R03",
                "case_id": "CASE-R03",
                "session_id": "API-SESS-1",
            },
            headers=dispute_hdrs,
        )
        assert refuse_resp.status_code == 200
        assert refuse_resp.json()["refused"] is True

        leak_resp = client.post(
            "/api/copilot/chat",
            json={
                "user_query": "Check PAN 4111 2222 3333 4444",
                "case_id": "CASE-R03",
                "session_id": "API-SESS-1",
            },
            headers=dispute_hdrs,
        )
        assert leak_resp.status_code == 400

        # 3. Privileged payout hold proposal (with Idempotency-Key), approval, execute, verify, reverse.
        prop_body = {
            "action_type": "hold_merchant_payout",
            "case_id": "CASE-R03",
            "merchant_id": "M-20431",
            "reason": "Elevated ring chargeback ratio on M-20431.",
            "expected_impact": "Pause settlement payouts for M-20431.",
            "rollback_plan": "Release payout hold after compliance review.",
        }
        prop_resp = client.post(
            "/api/approvals",
            json=prop_body,
            headers={**dispute_hdrs, "Idempotency-Key": "api-hold-1"},
        )
        assert prop_resp.status_code == 200
        app_id = prop_resp.json()["approval_id"]
        assert prop_resp.json()["requested_by"] == "analyst-dispute-1"
        assert prop_resp.json()["requested_role"] == "dispute_analyst"

        # Conflicting Idempotency-Key header vs body is rejected.
        assert (
            client.post(
                "/api/approvals",
                json={**prop_body, "idempotency_key": "other-key"},
                headers={**dispute_hdrs, "Idempotency-Key": "api-hold-1"},
            ).status_code
            == 400
        )

        # dispute_analyst cannot approve merchant payout hold -> 403; fraud_lead approves -> 200.
        assert (
            client.post(
                f"/api/approvals/{app_id}/approve",
                json={"comment": "try approve"},
                headers=dispute_hdrs,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/approvals/{app_id}/approve",
                json={"comment": "approved hold"},
                headers=lead_hdrs,
            ).status_code
            == 200
        )
        assert client.post(f"/api/approvals/{app_id}/execute", headers=lead_hdrs).status_code == 200
        assert (
            client.post(
                f"/api/approvals/{app_id}/verify",
                json={"notes": "verified"},
                headers=comp_hdrs,
            ).status_code
            == 200
        )
        rev_resp = client.post(
            f"/api/approvals/{app_id}/reverse",
            json={"reversal_reason": "cleared after review"},
            headers=comp_hdrs,
        )
        assert rev_resp.status_code == 200
        assert rev_resp.json()["status"] == "reversed"

        # 4. Audited unmask RBAC & AI Gateway usage RBAC + Audit logs.
        vault = client.app.state.vault
        ps_token = vault.tokenise_person("Rahul Kumar")
        assert (
            client.post(
                "/api/unmask",
                json={"token": ps_token, "reason": "check"},
                headers=dispute_hdrs,
            ).status_code
            == 403
        )
        unmask_ok = client.post(
            "/api/unmask",
            json={"token": ps_token, "reason": "compliance audit", "case_id": "CASE-R03"},
            headers=comp_hdrs,
        )
        assert unmask_ok.status_code == 200
        assert unmask_ok.json()["clear_value"].lower() == "rahul kumar"

        assert client.get("/api/gateway/usage", headers=dispute_hdrs).status_code == 403
        usage_ok = client.get("/api/gateway/usage", headers=comp_hdrs)
        assert usage_ok.status_code == 200
        assert usage_ok.json()["successful_calls"] >= 1

        audit_resp = client.get("/api/audit-logs", headers=lead_hdrs)
        assert audit_resp.status_code == 200
        assert len(audit_resp.json()) >= 1
