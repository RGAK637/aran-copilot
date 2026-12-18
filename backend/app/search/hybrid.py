"""SQLite FTS5 + sqlite-vec Reciprocal Rank Fusion (RRF) hybrid search service."""

import json
import sqlite3
from collections.abc import Iterable

from app.config import Settings, get_settings
from app.search.embeddings import (
    DEFAULT_EMBEDDING_DIM,
    EmbeddingProvider,
    EmbeddingUnavailableError,
    OpenAIEmbeddingProvider,
)
from app.search.models import (
    HybridSearchHit,
    HybridSearchResponse,
    IndexSyncSummary,
    SearchFilters,
    VectorIndexStatus,
    VectorSearchHit,
)
from app.search.vector_index import (
    VectorSearchUnavailableError,
    get_vector_index_status,
    search_documents_vec,
    sync_vector_index,
)
from app.security.leakage import SensitiveDataLeakError
from app.store.models import SearchHit
from app.store.repository import OperationalRepository, can_access_restricted

DEFAULT_RRF_K = 60

_SAFE_FALLBACK_MESSAGES: dict[str, str] = {
    "vector_disabled": "Vector search is disabled; using SQLite FTS5 BM25 fallback.",
    "vector_index_unavailable": "Vector index is unavailable; using SQLite FTS5 BM25 fallback.",
    "vector_schema_outdated": "Vector index requires re-sync; using SQLite FTS5 BM25 fallback.",
    "vector_dimension_mismatch": (
        "Vector index configuration mismatch; using SQLite FTS5 BM25 fallback."
    ),
    "ai_unconfigured": (
        "Embedding provider is not configured; using SQLite FTS5 BM25 fallback."
    ),
    "embedding_unconfigured": (
        "Embedding provider is not configured; using SQLite FTS5 BM25 fallback."
    ),
    "embedding_unavailable": "Embedding service is unavailable; using SQLite FTS5 BM25 fallback.",
    "budget_exceeded": "AI budget cap reached; using SQLite FTS5 BM25 fallback.",
    "daily_budget_exceeded": "Daily AI budget cap reached; using SQLite FTS5 BM25 fallback.",
    "session_budget_exceeded": "Session AI budget cap reached; using SQLite FTS5 BM25 fallback.",
    "unknown_model_pricing_blocked": (
        "Model pricing is unknown under active budget; using SQLite FTS5 BM25 fallback."
    ),
    "vector_query_error": "Vector search encountered an error; using SQLite FTS5 BM25 fallback.",
    "vector_unavailable": "Vector search is unavailable; using SQLite FTS5 BM25 fallback.",
}


def _classify_fallback_error(exc: Exception) -> tuple[str, str]:
    reason_code = getattr(exc, "reason_code", None)
    if not isinstance(reason_code, str) or reason_code not in _SAFE_FALLBACK_MESSAGES:
        reason_code = "vector_query_error" if isinstance(exc, sqlite3.Error) else "vector_unavailable"
    return reason_code, _SAFE_FALLBACK_MESSAGES[reason_code]


def _fallback_snippet(text: str, max_len: int = 180) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3].rstrip() + "..."


def reciprocal_rank_fusion(
    bm25_hits: list[SearchHit],
    vec_hits: list[VectorSearchHit],
    *,
    rrf_k: int = DEFAULT_RRF_K,
    limit: int = 10,
    metadata_by_doc_id: dict[str, dict[str, str]] | None = None,
) -> list[HybridSearchHit]:
    """Combine FTS5 BM25 and vector KNN rankings via Reciprocal Rank Fusion."""
    if rrf_k <= 0:
        raise ValueError("rrf_k must be positive")
    if limit <= 0:
        return []

    meta_lookup = metadata_by_doc_id or {}
    merged: dict[str, dict[str, object]] = {}

    for rank, hit in enumerate(bm25_hits, start=1):
        entry = merged.setdefault(
            hit.doc_id,
            {
                "doc_id": hit.doc_id,
                "doc_type": hit.doc_type,
                "title": hit.title,
                "snippet": hit.snippet,
                "text": hit.text,
                "rrf_score": 0.0,
                "bm25_score": None,
                "bm25_rank": None,
                "vec_distance": None,
                "vec_similarity": None,
                "vec_rank": None,
                "merchant_id": hit.merchant_id,
                "reason_code": hit.reason_code,
                "payment_method": hit.payment_method,
                "doc_date": hit.doc_date,
                "case_id": hit.case_id,
                "untrusted_data": hit.untrusted_data,
                "restricted": hit.restricted,
                "metadata": meta_lookup.get(hit.doc_id, {}),
            },
        )
        entry["rrf_score"] = float(entry["rrf_score"]) + (1.0 / (rrf_k + rank))
        entry["bm25_score"] = hit.bm25_score
        entry["bm25_rank"] = rank
        if hit.snippet:
            entry["snippet"] = hit.snippet

    for rank, hit in enumerate(vec_hits, start=1):
        entry = merged.setdefault(
            hit.doc_id,
            {
                "doc_id": hit.doc_id,
                "doc_type": hit.doc_type,
                "title": hit.title,
                "snippet": _fallback_snippet(hit.text),
                "text": hit.text,
                "rrf_score": 0.0,
                "bm25_score": None,
                "bm25_rank": None,
                "vec_distance": None,
                "vec_similarity": None,
                "vec_rank": None,
                "merchant_id": hit.merchant_id,
                "reason_code": hit.reason_code,
                "payment_method": hit.payment_method,
                "doc_date": hit.doc_date,
                "case_id": hit.case_id,
                "untrusted_data": hit.untrusted_data,
                "restricted": hit.restricted,
                "metadata": hit.metadata or meta_lookup.get(hit.doc_id, {}),
            },
        )
        entry["rrf_score"] = float(entry["rrf_score"]) + (1.0 / (rrf_k + rank))
        entry["vec_distance"] = hit.vec_distance
        entry["vec_similarity"] = hit.vec_similarity
        entry["vec_rank"] = rank
        if hit.metadata and not entry["metadata"]:
            entry["metadata"] = hit.metadata

    ordered = sorted(
        merged.values(),
        key=lambda item: (
            -float(item["rrf_score"]),
            -(float(item["bm25_score"]) if item["bm25_score"] is not None else -1.0),
            float(item["vec_distance"]) if item["vec_distance"] is not None else 999.0,
            str(item["doc_id"]),
        ),
    )

    results: list[HybridSearchHit] = []
    for item in ordered[:limit]:
        results.append(
            HybridSearchHit(
                doc_id=str(item["doc_id"]),
                doc_type=str(item["doc_type"]),
                title=str(item["title"]),
                snippet=str(item["snippet"]),
                text=str(item["text"]),
                rrf_score=round(float(item["rrf_score"]), 8),
                bm25_score=float(item["bm25_score"]) if item["bm25_score"] is not None else None,
                bm25_rank=int(item["bm25_rank"]) if item["bm25_rank"] is not None else None,
                vec_distance=(
                    float(item["vec_distance"]) if item["vec_distance"] is not None else None
                ),
                vec_similarity=(
                    float(item["vec_similarity"]) if item["vec_similarity"] is not None else None
                ),
                vec_rank=int(item["vec_rank"]) if item["vec_rank"] is not None else None,
                merchant_id=str(item["merchant_id"]),
                reason_code=str(item["reason_code"]),
                payment_method=str(item["payment_method"]),
                doc_date=str(item["doc_date"]),
                case_id=str(item["case_id"]),
                untrusted_data=bool(item["untrusted_data"]),
                restricted=bool(item["restricted"]),
                metadata=dict(item["metadata"]),  # type: ignore[arg-type]
            )
        )
    return results


class HybridSearchService:
    """SQLite FTS5 + sqlite-vec RRF hybrid search with RBAC filters and BM25 fallback."""

    def __init__(
        self,
        repo: OperationalRepository,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        rrf_k: int = DEFAULT_RRF_K,
        log_fallback_warnings: bool = True,
        forbidden_values: Iterable[str] = (),
    ) -> None:
        self._repo = repo
        self._embedding_provider = embedding_provider
        self._rrf_k = rrf_k
        self._log_fallback_warnings = log_fallback_warnings
        self._forbidden_values = tuple(forbidden_values)

    def status(self) -> VectorIndexStatus:
        """Return sqlite-vec availability and document indexing coverage."""
        model = self._embedding_provider.model_name if self._embedding_provider else ""
        dim = self._embedding_provider.dimensions if self._embedding_provider else DEFAULT_EMBEDDING_DIM
        return get_vector_index_status(self._repo, embedding_model=model, embedding_dim=dim)

    def sync_index(self, *, reset: bool = False, batch_size: int = 32) -> IndexSyncSummary:
        """Sync masked operational documents into sqlite-vec."""
        if self._embedding_provider is None:
            raise EmbeddingUnavailableError(
                "No embedding provider configured.",
                reason_code="embedding_unconfigured",
            )
        return sync_vector_index(
            self._repo,
            self._embedding_provider,
            reset=reset,
            batch_size=batch_size,
            forbidden_values=self._forbidden_values,
        )

    def _load_metadata_for_docs(self, doc_ids: list[str]) -> dict[str, dict[str, str]]:
        if not doc_ids:
            return {}
        placeholders = ", ".join("?" for _ in doc_ids)
        rows = self._repo.conn.execute(
            f"SELECT doc_id, metadata_json FROM documents WHERE doc_id IN ({placeholders})",
            doc_ids,
        ).fetchall()
        return {
            str(row["doc_id"]): json.loads(str(row["metadata_json"]))
            for row in rows
        }

    def search(
        self,
        query: str,
        *,
        actor_role: str,
        actor_id: str = "system",
        filters: SearchFilters | None = None,
        limit: int = 10,
        candidate_limit: int | None = None,
        rrf_k: int | None = None,
    ) -> HybridSearchResponse:
        """Run hybrid FTS5 + vector search with RBAC filtering and BM25 fallback."""
        cleaned = query.strip()
        active_rrf_k = rrf_k if rrf_k is not None else self._rrf_k
        if not cleaned or limit <= 0:
            return HybridSearchResponse(
                query=query,
                mode="hybrid" if self._repo.is_vector_available() else "bm25_fallback",
                fallback_used=False,
                rrf_k=active_rrf_k,
                hits=[],
            )

        active_filters = filters or SearchFilters()
        cand_limit = candidate_limit or max(limit * 4, 25)

        bm25_hits = self._repo.search_documents_fts(
            cleaned,
            actor_role=actor_role,
            doc_type=active_filters.doc_type,
            merchant_id=active_filters.merchant_id,
            reason_code=active_filters.reason_code,
            payment_method=active_filters.payment_method,
            date_from=active_filters.date_from,
            date_to=active_filters.date_to,
            case_id=active_filters.case_id,
            limit=cand_limit,
        )

        vec_hits: list[VectorSearchHit] = []
        mode: str = "hybrid"
        fallback_used = False
        warning: str | None = None

        try:
            if self._embedding_provider is None:
                raise VectorSearchUnavailableError(
                    "No embedding provider configured.",
                    reason_code="embedding_unconfigured",
                )
            vec_hits = search_documents_vec(
                self._repo,
                cleaned,
                self._embedding_provider,
                actor_role=actor_role,
                filters=active_filters,
                limit=cand_limit,
                forbidden_values=self._forbidden_values,
            )
        except SensitiveDataLeakError:
            raise
        except (
            VectorSearchUnavailableError,
            EmbeddingUnavailableError,
            sqlite3.Error,
            RuntimeError,
        ) as exc:
            error_category, safe_warning = _classify_fallback_error(exc)
            mode = "bm25_fallback"
            fallback_used = True
            warning = safe_warning
            if self._log_fallback_warnings:
                self._repo.append_audit_log(
                    actor_id=actor_id,
                    actor_role=actor_role,
                    event_type="SEARCH_VECTOR_FALLBACK",
                    severity="LOW",
                    source="search.hybrid",
                    target_id="docs_vec",
                    detail=safe_warning,
                    metadata={
                        "error_category": error_category,
                        "bm25_candidates": len(bm25_hits),
                        "doc_type": active_filters.doc_type or "",
                        "case_id": active_filters.case_id or "",
                    },
                )

        candidate_ids = list({h.doc_id for h in bm25_hits} | {h.doc_id for h in vec_hits})
        meta_lookup = self._load_metadata_for_docs(candidate_ids)

        fused = reciprocal_rank_fusion(
            bm25_hits,
            vec_hits,
            rrf_k=active_rrf_k,
            limit=limit,
            metadata_by_doc_id=meta_lookup,
        )

        # Defense-in-depth RBAC guard: restricted docs never leak to unentitled callers.
        if not can_access_restricted(actor_role):
            fused = [hit for hit in fused if not hit.restricted]

        return HybridSearchResponse(
            query=cleaned,
            mode=mode,  # type: ignore[arg-type]
            fallback_used=fallback_used,
            warning=warning,
            rrf_k=active_rrf_k,
            hits=fused,
            bm25_candidates=len(bm25_hits),
            vec_candidates=len(vec_hits),
        )


def build_search_service(
    repo: OperationalRepository,
    *,
    settings: Settings | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    rrf_k: int = DEFAULT_RRF_K,
    forbidden_values: Iterable[str] = (),
) -> HybridSearchService:
    """Create a HybridSearchService wired to OpenAI embeddings via AIGateway."""
    resolved = settings or get_settings()
    forbidden = tuple(forbidden_values)
    provider = embedding_provider or OpenAIEmbeddingProvider(
        settings=resolved,
        forbidden_values=forbidden,
        repo=repo,
    )
    return HybridSearchService(
        repo,
        embedding_provider=provider,
        rrf_k=rrf_k,
        forbidden_values=forbidden,
    )
