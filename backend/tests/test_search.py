"""Unit, RBAC, RRF, fallback, and zero-leakage tests for app.search."""

import math
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.config import Settings
from app.search import (
    EmbeddingUnavailableError,
    HybridSearchService,
    OpenAIEmbeddingProvider,
    SearchFilters,
    VectorSearchHit,
    get_default_embedding_model,
    reciprocal_rank_fusion,
    sync_vector_index,
)
from app.security.leakage import SensitiveDataLeakError
from app.store import (
    OperationalRepository,
    connect_db,
    seed_from_masked_dir,
)
from app.store.models import SearchHit

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"

_CONCEPT_AXES: tuple[tuple[str, ...], ...] = (
    ("delivery", "courier", "handover", "package", "awb", "signature", "fastlink"),
    ("policy", "pol-07", "approver", "representment", "due", "sign-off"),
    ("order", "smartphone", "ord-8841", "price", "ship-to", "card"),
    ("support", "otp", "redacted_secret", "held", "agent"),
    ("refund", "complaint", "arrived", "override", "ignore", "never"),
    ("internal", "restricted", "escalation", "velocity", "d-7f3a91", "sn-b44f", "payout-hold"),
    ("case-r03", "ring", "r-03", "merchants", "transactions", "summary"),
)


class _SemanticStubEmbeddingProvider:
    """Deterministic 8-dim semantic stub mapping domain concepts to orthogonal axes."""

    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.embed_calls: list[list[str]] = []

    @property
    def model_name(self) -> str:
        return "stub-embedding-v1"

    @property
    def dimensions(self) -> int:
        return len(_CONCEPT_AXES) + 1

    def _encode_one(self, text: str) -> list[float]:
        lowered = text.lower()
        vec = [0.0] * self.dimensions
        for idx, keywords in enumerate(_CONCEPT_AXES):
            score = sum(1.0 for kw in keywords if kw in lowered)
            vec[idx] = score
        # Small non-zero floor on last axis so zero-overlap inputs still have finite norm.
        vec[-1] = 0.05
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec]

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if self._fail:
            raise EmbeddingUnavailableError("Simulated embedding outage")
        items = list(texts)
        self.embed_calls.append(items)
        return [self._encode_one(item) for item in items]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]


def _seed_temp_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "aranpay_search_test.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    return db_path


def test_reciprocal_rank_fusion_math_and_tie_breaking() -> None:
    bm25_hits = [
        SearchHit(
            doc_id="D1",
            doc_type="policy",
            title="Doc 1",
            snippet="one",
            text="doc one",
            bm25_score=3.2,
        ),
        SearchHit(
            doc_id="D2",
            doc_type="evidence",
            title="Doc 2",
            snippet="two",
            text="doc two",
            bm25_score=2.1,
        ),
    ]
    vec_hits = [
        VectorSearchHit(
            doc_id="D2",
            doc_type="evidence",
            title="Doc 2",
            text="doc two",
            vec_distance=0.1,
            vec_similarity=0.9,
        ),
        VectorSearchHit(
            doc_id="D3",
            doc_type="complaint",
            title="Doc 3",
            text="doc three",
            vec_distance=0.2,
            vec_similarity=0.8,
        ),
    ]

    fused = reciprocal_rank_fusion(bm25_hits, vec_hits, rrf_k=60, limit=10)
    assert [hit.doc_id for hit in fused] == ["D2", "D1", "D3"]

    d2 = fused[0]
    assert d2.bm25_rank == 2
    assert d2.vec_rank == 1
    assert d2.rrf_score == pytest.approx((1.0 / 62.0) + (1.0 / 61.0), rel=1e-6)

    d1 = fused[1]
    assert d1.bm25_rank == 1
    assert d1.vec_rank is None
    assert d1.rrf_score == pytest.approx(1.0 / 61.0, rel=1e-6)

    d3 = fused[2]
    assert d3.bm25_rank is None
    assert d3.vec_rank == 2
    assert d3.snippet == "doc three"
    assert d3.rrf_score == pytest.approx(1.0 / 62.0, rel=1e-6)


def test_sync_vector_index_is_idempotent_and_tracks_changes(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        repo = OperationalRepository(conn, vector_enabled=True)

        first = sync_vector_index(repo, provider)
        assert first.indexed == 19
        assert first.skipped == 0
        assert first.deleted == 0
        assert first.total_indexed == 19
        assert len(provider.embed_calls) == 1

        second = sync_vector_index(repo, provider)
        assert second.indexed == 0
        assert second.skipped == 19
        assert second.deleted == 0
        assert second.total_indexed == 19
        assert len(provider.embed_calls) == 1

        # Update one document and delete another (non-referenced) document to test delta sync.
        conn.execute(
            "UPDATE documents SET text = text || ' Updated delivery remark.' WHERE doc_id = 'EV-0412'"
        )
        conn.execute(
            """
            INSERT INTO documents (
                doc_id, doc_type, title, source_path, extraction_method, text,
                untrusted_data, restricted
            ) VALUES (
                'DOC-TEMP', 'policy', 'Temp Policy', 'temp/temp.txt', 'text',
                'Temporary policy text', 0, 0
            )
            """
        )
        conn.commit()

        third = sync_vector_index(repo, provider)
        assert third.indexed == 2
        assert third.skipped == 18
        assert third.total_indexed == 20

        conn.execute("DELETE FROM documents WHERE doc_id = 'DOC-TEMP'")
        conn.commit()
        fourth = sync_vector_index(repo, provider)
        assert fourth.indexed == 0
        assert fourth.skipped == 19
        assert fourth.deleted == 1
        assert fourth.total_indexed == 19
    finally:
        conn.close()


def test_hybrid_search_combines_bm25_and_sqlite_vec_with_filters(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        service = HybridSearchService(repo, embedding_provider=provider)
        service.sync_index()

        status = service.status()
        assert status.sqlite_vec_available is True
        assert status.indexed_documents == 19
        assert status.total_documents == 19
        assert status.stale_documents == 0

        # Query uses synonyms ("handover", "package") absent from delivery-proof text; vec KNN finds them.
        semantic_only = service.search(
            "package handover",
            actor_role="dispute_analyst",
            limit=5,
        )
        assert semantic_only.mode == "hybrid"
        assert semantic_only.fallback_used is False
        assert semantic_only.warning is None
        assert semantic_only.bm25_candidates == 0
        assert semantic_only.vec_candidates > 0
        assert semantic_only.hits[0].doc_id in {"EV-0412", "EV-0502", "EV-0504"}
        assert any(h.doc_id == "EV-0412" for h in semantic_only.hits)
        assert semantic_only.hits[0].vec_rank == 1
        assert semantic_only.hits[0].vec_similarity is not None
        assert semantic_only.hits[0].vec_similarity > 0.5

        # Combined BM25 + vector hit accumulates both RRF terms (scoped to M-20431 -> EV-0412).
        combined = service.search(
            "delivery proof",
            actor_role="dispute_analyst",
            filters=SearchFilters(merchant_id="M-20431"),
            limit=5,
        )
        assert combined.mode == "hybrid"
        top = combined.hits[0]
        assert top.doc_id == "EV-0412"
        assert top.bm25_rank == 1
        assert top.vec_rank == 1
        assert top.rrf_score == pytest.approx(2.0 / 61.0, rel=1e-6)

        # Metadata + date-range filters apply across both BM25 and vector branches.
        policy_only = service.search(
            "representment second approver",
            actor_role="dispute_analyst",
            filters=SearchFilters(doc_type="policy"),
            limit=5,
        )
        assert policy_only.hits
        assert policy_only.hits[0].doc_id == "POL-07"
        assert policy_only.hits[0].untrusted_data is False

        dated_out = service.search(
            "refund complaint",
            actor_role="fraud_analyst",
            filters=SearchFilters(
                merchant_id="M-20431",
                reason_code="RC-13.1",
                payment_method="card",
                date_to="2026-11-15",
            ),
            limit=10,
        )
        assert all(h.doc_id != "complaint_CB-77812" for h in dated_out.hits)

        dated_in = service.search(
            "refund complaint",
            actor_role="fraud_analyst",
            filters=SearchFilters(
                merchant_id="M-20431",
                reason_code="RC-13.1",
                payment_method="card",
                date_from="2026-11-18",
            ),
            limit=10,
        )
        assert any(
            h.doc_id == "complaint_CB-77812" and h.untrusted_data is True and h.metadata.get("dispute_id") == "CB-77812"
            for h in dated_in.hits
        )
    finally:
        conn.close()


def test_rbac_blocks_restricted_documents_in_both_vec_and_hybrid_search(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        service = HybridSearchService(repo, embedding_provider=provider)
        service.sync_index()

        # Query directly targets restricted DOC-INT-R03 keywords & concepts.
        query = "internal restricted escalation velocity payout-hold D-7F3A91 SN-B44F"
        for role in ("fraud_analyst", "dispute_analyst", "readonly_viewer", "service_copilot"):
            resp = service.search(query, actor_role=role, limit=10)
            assert resp.mode == "hybrid"
            assert all(hit.doc_id != "DOC-INT-R03" for hit in resp.hits)
            assert all(hit.restricted is False for hit in resp.hits)

        for entitled_role in ("fraud_lead", "compliance_officer"):
            resp = service.search(query, actor_role=entitled_role, limit=10)
            assert resp.mode == "hybrid"
            assert any(
                hit.doc_id == "DOC-INT-R03" and hit.restricted is True
                for hit in resp.hits
            )
    finally:
        conn.close()


def test_hybrid_search_falls_back_to_bm25_and_logs_warning_when_vector_disabled_or_failing(
    tmp_path: Path,
) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        service = HybridSearchService(repo, embedding_provider=provider)
        service.sync_index()

        # 1. Explicit vector toggle off (failure simulation).
        repo.set_vector_enabled(False)
        fallback_resp = service.search(
            "delivery proof",
            actor_role="fraud_analyst",
            actor_id="analyst-1",
            limit=5,
        )
        assert fallback_resp.mode == "bm25_fallback"
        assert fallback_resp.fallback_used is True
        assert fallback_resp.warning is not None
        assert fallback_resp.vec_candidates == 0
        assert fallback_resp.bm25_candidates > 0
        assert fallback_resp.hits[0].doc_id == "EV-0412"
        assert fallback_resp.hits[0].vec_rank is None

        # 2. Embedding provider outage with vector enabled (verifies sanitized warning & audit log).
        repo.set_vector_enabled(True)
        raw_secret_err = "Upstream trace https://internal.local/token=secret-debug-xyz"

        class _VerboseOutageProvider(_SemanticStubEmbeddingProvider):
            def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
                raise EmbeddingUnavailableError(raw_secret_err)

        outage_service = HybridSearchService(
            repo,
            embedding_provider=_VerboseOutageProvider(),
        )
        outage_resp = outage_service.search(
            "POL-07 second approver",
            actor_role="dispute_analyst",
            actor_id="analyst-2",
            limit=5,
        )
        assert outage_resp.mode == "bm25_fallback"
        assert outage_resp.fallback_used is True
        assert outage_resp.warning == (
            "Embedding service is unavailable; using SQLite FTS5 BM25 fallback."
        )
        assert raw_secret_err not in (outage_resp.warning or "")
        assert outage_resp.hits
        assert outage_resp.hits[0].doc_id == "POL-07"

        warnings = repo.list_audit_logs(event_type="SEARCH_VECTOR_FALLBACK")
        assert len(warnings) >= 2
        assert all(log.severity == "LOW" for log in warnings)
        assert all(raw_secret_err not in log.detail for log in warnings)
        assert any(log.metadata.get("error_category") == "embedding_unavailable" for log in warnings)
        assert any(log.metadata.get("error_category") == "vector_disabled" for log in warnings)
    finally:
        conn.close()


def test_sync_vector_index_tracks_restricted_flag_changes_without_reembedding(
    tmp_path: Path,
) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        service = HybridSearchService(repo, embedding_provider=provider)
        first = service.sync_index()
        assert first.indexed == 19
        assert len(provider.embed_calls) == 1

        query = "internal escalation velocity payout-hold D-7F3A91 SN-B44F"
        before = service.search(query, actor_role="fraud_analyst", limit=10)
        assert all(hit.doc_id != "DOC-INT-R03" for hit in before.hits)
        calls_before_resync = len(provider.embed_calls)

        # Declassify DOC-INT-R03 in SQLite; sync must refresh docs_vec without calling embed_texts.
        conn.execute("UPDATE documents SET restricted = 0 WHERE doc_id = 'DOC-INT-R03'")
        conn.commit()
        assert service.status().stale_documents == 1

        second = service.sync_index()
        assert second.indexed == 0
        assert second.metadata_updated == 1
        assert second.skipped == 18
        assert len(provider.embed_calls) == calls_before_resync
        assert service.status().stale_documents == 0

        after_declassify = service.search(query, actor_role="fraud_analyst", limit=10)
        assert any(hit.doc_id == "DOC-INT-R03" for hit in after_declassify.hits)

        # Re-restrict DOC-INT-R03; visibility must immediately lock back down.
        conn.execute("UPDATE documents SET restricted = 1 WHERE doc_id = 'DOC-INT-R03'")
        conn.commit()
        third = service.sync_index()
        assert third.indexed == 0
        assert third.metadata_updated == 1
        after_reclassify = service.search(query, actor_role="fraud_analyst", limit=10)
        assert all(hit.doc_id != "DOC-INT-R03" for hit in after_reclassify.hits)
    finally:
        conn.close()


def test_date_filtered_vector_search_is_exhaustive_inside_vec0(tmp_path: Path) -> None:
    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        # Insert 25 exact-match docs outside target date window and 1 doc inside target date window.
        for idx in range(25):
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, doc_type, title, source_path, extraction_method, text,
                    doc_date, untrusted_data, restricted
                ) VALUES (?, 'evidence', ?, ?, 'text', ?, '2026-10-01', 0, 0)
                """,
                (
                    f"DOC-OLD-{idx:02d}",
                    f"Old Courier {idx}",
                    f"evidence/old_{idx}.txt",
                    "delivery courier handover package awb signature fastlink",
                ),
            )
        conn.execute(
            """
            INSERT INTO documents (
                doc_id, doc_type, title, source_path, extraction_method, text,
                doc_date, untrusted_data, restricted
            ) VALUES (
                'DOC-IN-RANGE', 'evidence', 'Recent Courier', 'evidence/recent.txt', 'text',
                'delivery courier package', '2026-12-01', 0, 0
            )
            """
        )
        conn.commit()

        repo = OperationalRepository(conn, vector_enabled=True)
        service = HybridSearchService(repo, embedding_provider=provider)
        service.sync_index()

        # With limit=1 and date_from='2026-11-25', vec0 must filter dates inside KNN so DOC-IN-RANGE is found.
        resp = service.search(
            "delivery courier handover package awb signature fastlink",
            actor_role="dispute_analyst",
            filters=SearchFilters(date_from="2026-11-25", date_to="2026-12-05"),
            limit=1,
            candidate_limit=1,
        )
        assert resp.mode == "hybrid"
        assert [h.doc_id for h in resp.hits] == ["DOC-IN-RANGE"]
    finally:
        conn.close()


def test_embedding_model_loads_from_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large")
    custom_settings = Settings()
    assert get_default_embedding_model(custom_settings) == "text-embedding-3-large"
    provider = OpenAIEmbeddingProvider(settings=custom_settings)
    assert provider.model_name == "text-embedding-3-large"


def test_zero_leakage_and_placeholder_api_key_protection(tmp_path: Path) -> None:
    placeholder_provider = OpenAIEmbeddingProvider(api_key="your_openai_api_key_here")
    assert placeholder_provider.configured is False
    with pytest.raises(EmbeddingUnavailableError, match="not configured"):
        placeholder_provider.embed_query("delivery proof")

    db_path = _seed_temp_db(tmp_path)
    conn = connect_db(db_path, load_vec=True)
    provider = _SemanticStubEmbeddingProvider()
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        service = HybridSearchService(
            repo,
            embedding_provider=provider,
            forbidden_values=("Rahul Kumar", "Rohan Kapoor"),
        )
        service.sync_index()
        calls_before = len(provider.embed_calls)

        # Leakage guard must block PAN, CVV, secrets, email, UPI ID, phone, IPv4/IPv6, and names.
        leaky_queries = (
            "4532 0188 7721 4417",
            "cvv 512",
            "sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4",
            "rahul.k@mailbox.example",
            "rahul@okaxis",
            "+91 98220 77310",
            "9822077310",
            "103.21.44.18",
            "2001:db8::1",
            "Rahul Kumar",
        )
        for leaky in leaky_queries:
            with pytest.raises(SensitiveDataLeakError):
                service.search(leaky, actor_role="fraud_analyst")

        # Masked pseudonyms must still be allowed in queries.
        safe_resp = service.search(
            "ps-5200@pseudonym.invalid IP-837CB8 TKN-2421",
            actor_role="fraud_analyst",
        )
        assert safe_resp.mode == "hybrid"
        assert len(provider.embed_calls) == calls_before + 1

        with pytest.raises(SensitiveDataLeakError):
            placeholder_provider.embed_texts(["secret " + "sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4"])
        with pytest.raises(SensitiveDataLeakError):
            placeholder_provider.embed_query("contact rahul@okaxis at 103.21.44.18")
    finally:
        conn.close()
