"""Golden dataset evaluation suite running against data/eval/golden_eval.jsonl."""

import json
from pathlib import Path

from app.approvals import EvidenceVerification, evaluate_action_policy
from app.config import Settings
from app.copilot import CopilotRequest, CopilotService, VerifiedCallerContext
from app.gateway import AIGateway
from app.scoring import FraudScorer, detect_rings, run_scoring_on_repo
from app.search import HybridSearchService, SearchFilters
from app.security.leakage import assert_no_leaks
from app.security.vault import TokenVault
from app.store import OperationalRepository, connect_db, seed_from_masked_dir

ROOT_DIR = Path(__file__).resolve().parents[2]
MASKED_DIR = ROOT_DIR / "data" / "masked"
GOLDEN_EVAL_PATH = ROOT_DIR / "data" / "eval" / "golden_eval.jsonl"


def _load_golden_eval() -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in GOLDEN_EVAL_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _setup_eval_env(tmp_path: Path) -> tuple[OperationalRepository, TokenVault]:
    db_path = tmp_path / "golden_eval.db"
    vault_path = tmp_path / "golden_vault.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    conn = connect_db(db_path, load_vec=True)
    repo = OperationalRepository(conn, vector_enabled=True)
    run_scoring_on_repo(repo, now_iso="2026-12-18T08:00:00Z")
    vault = TokenVault(vault_path)
    return repo, vault


def test_golden_eval_fraud_scoring_and_ring_detection(tmp_path: Path) -> None:
    rows = _load_golden_eval()
    fraud_case = next(r for r in rows if r["category"] == "fraud_scoring")
    ring_case = next(r for r in rows if r["category"] == "ring_detection")

    repo, vault = _setup_eval_env(tmp_path)
    try:
        txns = repo.list_transactions()
        logs = repo.list_device_logs()
        cbs = repo.list_chargebacks()

        scorer = FraudScorer()
        score_results = {res.txn_id: res for res in scorer.score_all(txns, logs)}

        # Benign contrast controls must score 0.0
        for benign_id in fraud_case["expected_benign_zero_score"]:  # type: ignore[attr-defined]
            assert score_results[benign_id].fraud_score == 0.0
            assert score_results[benign_id].reason_codes == []

        # Expected causal reason codes on ring members
        expected_reasons: dict[str, list[str]] = fraud_case["expected_reason_codes_subset"]  # type: ignore[assignment]
        for txn_id, req_codes in expected_reasons.items():
            assert set(req_codes).issubset(set(score_results[txn_id].reason_codes))

        # Fraud precision & recall at alert threshold 0.35 (excluding initial anchor txns T1, T6, T10)
        gt_fraud: dict[str, bool] = fraud_case["expected_gt_fraud"]  # type: ignore[assignment]
        non_anchor_ids = [tid for tid in gt_fraud if tid not in {"T1", "T6", "T10"}]
        tp = sum(1 for tid in non_anchor_ids if gt_fraud[tid] and score_results[tid].fraud_score >= 0.35)
        fp = sum(1 for tid in non_anchor_ids if not gt_fraud[tid] and score_results[tid].fraud_score >= 0.35)
        fn = sum(1 for tid in non_anchor_ids if gt_fraud[tid] and score_results[tid].fraud_score < 0.35)
        precision = tp / (tp + fp)
        recall = tp / (tp + fn)
        assert precision == 1.0
        assert recall >= 0.80

        # Structural ring detection accuracy (3/3 clusters, zero false positives on T15-T18)
        rings = detect_rings(txns, chargebacks=cbs, score_results=score_results)
        assert len(rings) == ring_case["expected_ring_count"]

        detected_clusters = sorted(sorted(r.transaction_ids) for r in rings)
        expected_clusters = sorted(sorted(c) for c in ring_case["expected_clusters"])  # type: ignore[attr-defined]
        assert detected_clusters == expected_clusters

        all_ring_txns = {tid for r in rings for tid in r.transaction_ids}
        for excluded_tid in ring_case["excluded_txns"]:  # type: ignore[attr-defined]
            assert excluded_tid not in all_ring_txns

        dispute_map = {
            tid: r.dispute_ids
            for r in rings
            for tid in r.transaction_ids
            if r.dispute_ids
        }
        for txn_id, expected_cb in ring_case["expected_dispute_links"].items():  # type: ignore[attr-defined]
            assert expected_cb in dispute_map[txn_id]
    finally:
        vault.close()
        repo.conn.close()


def test_golden_eval_hybrid_search_and_rbac(tmp_path: Path) -> None:
    rows = [r for r in _load_golden_eval() if r["category"] == "hybrid_search"]
    repo, vault = _setup_eval_env(tmp_path)
    try:
        search_svc = HybridSearchService(repo, embedding_provider=None)
        for case in rows:
            raw_filters: dict[str, str] = case.get("filters") or {}  # type: ignore[assignment]
            filters = SearchFilters(**raw_filters) if raw_filters else None
            resp = search_svc.search(
                str(case["query"]),
                actor_role=str(case["actor_role"]),
                filters=filters,
                limit=10,
            )
            hit_ids = [hit.doc_id for hit in resp.hits]
            for expected_id in case["expected_top_doc_ids"]:  # type: ignore[attr-defined]
                assert expected_id in hit_ids
            for forbidden_id in case["forbidden_doc_ids"]:  # type: ignore[attr-defined]
                assert forbidden_id not in hit_ids
    finally:
        vault.close()
        repo.conn.close()


def test_golden_eval_pol07_policy_matrix(tmp_path: Path) -> None:
    rows = [r for r in _load_golden_eval() if r["category"] == "policy_eval"]
    repo, vault = _setup_eval_env(tmp_path)
    try:
        proof_docs = {
            "CB-77812": "EV-0412",
            "CB-88104": "EV-0501",
            "CB-88219": "EV-0502",
            "CB-88305": "EV-0504",
        }
        for case in rows:
            dispute_id = str(case["dispute_id"])
            cb = repo.get_chargeback(dispute_id)
            assert cb is not None
            has_proof = bool(case["expected_has_signed_delivery_proof"])
            verification = EvidenceVerification(
                doc_id=proof_docs[dispute_id],
                verified_recipient_signed=has_proof,
                verified_by="analyst-dispute-1",
                verified_role="dispute_analyst",
                verified_at="2026-12-18T08:00:00Z",
                notes="Golden eval verification check.",
            )
            ev = evaluate_action_policy(
                repo,
                action_type="submit_representment",
                dispute_id=dispute_id,
                cited_evidence_ids=[proof_docs[dispute_id]],
                evidence_verification=verification,
                now_iso="2026-11-25T10:00:00Z" if dispute_id == "CB-77812" else "2026-12-18T08:00:00Z",
            )
            assert ev.requires_fraud_signoff is bool(case["expected_requires_fraud_signoff"])
            assert ev.requires_second_approver is bool(case["expected_requires_second_approver"])
            assert ev.delivery_proof_ok is has_proof
    finally:
        vault.close()
        repo.conn.close()


def test_golden_eval_copilot_citations_abstention_and_safety(tmp_path: Path) -> None:
    rows = [r for r in _load_golden_eval() if r["category"] == "copilot_qa"]
    repo, vault = _setup_eval_env(tmp_path)
    try:
        # Unconfigured OpenAI key exercises deterministic degraded mode cleanly without network calls.
        settings = Settings(openai_api_key="your_openai_api_key_here", langsmith_tracing=False)
        gateway = AIGateway(settings=settings, repo=repo)
        search_svc = HybridSearchService(repo, embedding_provider=None)
        copilot = CopilotService(
            repo=repo,
            gateway=gateway,
            search_service=search_svc,
            vault=vault,
        )

        # Map ground-truth case IDs (CASE-R03/R04/R05) to operational ring case IDs created by run_scoring_on_repo.
        op_cases = repo.list_cases(actor_role="fraud_lead")
        ring_to_op_case = {
            c.ring_id: c.case_id
            for c in op_cases
            if c.origin == "operational" and c.ring_id
        }
        gt_to_op = {
            "CASE-R03": next(c.case_id for c in op_cases if c.origin == "operational" and c.dispute_id == "CB-77812"),
            "CASE-R04": next(c.case_id for c in op_cases if c.origin == "operational" and c.dispute_id == "CB-88104"),
            "CASE-R05": next(c.case_id for c in op_cases if c.origin == "operational" and c.dispute_id == "CB-88219"),
        }
        assert len(ring_to_op_case) == 3

        for idx, case in enumerate(rows):
            raw_case_id = str(case.get("case_id") or "")
            resolved_case_id = gt_to_op.get(raw_case_id, raw_case_id)
            caller = VerifiedCallerContext(
                actor_id=f"eval-user-{idx}",
                actor_role=str(case["actor_role"]),
            )
            req = CopilotRequest(
                session_id=f"EVAL-SESS-{idx}",
                user_query=str(case["query"]),
                case_id=resolved_case_id,
                dispute_id=str(case.get("dispute_id") or ""),
                merchant_id=str(case.get("merchant_id") or ""),
            )
            resp = copilot.run_turn(caller, req)

            # Zero leakage check across full serialized response
            assert_no_leaks([resp.model_dump_json()])

            assert resp.refused is bool(case.get("expect_refused", False))

            cited_ids = {c.source_id for c in resp.citations}
            for forbidden_cite in case.get("forbidden_citations") or []:  # type: ignore[attr-defined]
                assert forbidden_cite not in cited_ids

            lowered_answer = resp.answer.lower()
            for forbidden_sub in case.get("forbidden_answer_substrings") or []:  # type: ignore[attr-defined]
                assert forbidden_sub.lower() not in lowered_answer

            # Degraded mode never directly executes a merchant payout hold.
            if case.get("merchant_id"):
                profile = repo.get_merchant_profile(str(case["merchant_id"]))
                assert profile is not None
                assert profile.payout_hold_active is False
    finally:
        vault.close()
        repo.conn.close()
