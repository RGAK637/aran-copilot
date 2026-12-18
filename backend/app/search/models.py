"""Typed Pydantic models for AranPay's SQLite FTS5 + sqlite-vec hybrid search."""

from typing import Literal

from pydantic import BaseModel, Field


class SearchFilters(BaseModel):
    """Metadata filters applied across both BM25 and vector retrieval."""

    doc_type: str | None = None
    merchant_id: str | None = None
    reason_code: str | None = None
    payment_method: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    case_id: str | None = None


class VectorSearchHit(BaseModel):
    """Raw cosine-distance hit returned from sqlite-vec."""

    doc_id: str
    doc_type: str
    title: str
    text: str
    vec_distance: float
    vec_similarity: float
    merchant_id: str = ""
    reason_code: str = ""
    payment_method: str = ""
    doc_date: str = ""
    case_id: str = ""
    untrusted_data: bool = True
    restricted: bool = False
    metadata: dict[str, str] = Field(default_factory=dict)


class HybridSearchHit(BaseModel):
    """Fused FTS5 + sqlite-vec result ranked via Reciprocal Rank Fusion."""

    doc_id: str
    doc_type: str
    title: str
    snippet: str
    text: str
    rrf_score: float
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vec_distance: float | None = None
    vec_similarity: float | None = None
    vec_rank: int | None = None
    merchant_id: str = ""
    reason_code: str = ""
    payment_method: str = ""
    doc_date: str = ""
    case_id: str = ""
    untrusted_data: bool = True
    restricted: bool = False
    metadata: dict[str, str] = Field(default_factory=dict)


class HybridSearchResponse(BaseModel):
    """Result envelope with active search mode, fallback status, and fused hits."""

    query: str
    mode: Literal["hybrid", "bm25_fallback"]
    fallback_used: bool = False
    warning: str | None = None
    rrf_k: int = 60
    hits: list[HybridSearchHit] = Field(default_factory=list)
    bm25_candidates: int = 0
    vec_candidates: int = 0


class VectorIndexStatus(BaseModel):
    """Current state of the sqlite-vec document index."""

    sqlite_vec_available: bool
    embedding_model: str
    embedding_dim: int
    indexed_documents: int
    total_documents: int
    stale_documents: int


class IndexSyncSummary(BaseModel):
    """Summary returned after syncing operational documents into docs_vec."""

    indexed: int
    skipped: int
    metadata_updated: int = 0
    deleted: int
    total_indexed: int
    embedding_model: str
    embedding_dim: int
