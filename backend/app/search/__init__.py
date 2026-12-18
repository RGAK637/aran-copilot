"""Hybrid search package combining SQLite FTS5 BM25, sqlite-vec cosine KNN, and RRF."""

from app.search.embeddings import (
    DEFAULT_EMBEDDING_DIM,
    EmbeddingProvider,
    EmbeddingUnavailableError,
    OpenAIEmbeddingProvider,
    get_default_embedding_model,
    is_api_key_configured,
)
from app.search.hybrid import (
    DEFAULT_RRF_K,
    HybridSearchService,
    build_search_service,
    reciprocal_rank_fusion,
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
    ensure_vector_schema,
    format_document_for_embedding,
    get_vector_index_status,
    search_documents_vec,
    serialize_float32,
    sync_vector_index,
)

__all__ = [
    "DEFAULT_EMBEDDING_DIM",
    "DEFAULT_RRF_K",
    "EmbeddingProvider",
    "EmbeddingUnavailableError",
    "HybridSearchHit",
    "HybridSearchResponse",
    "HybridSearchService",
    "IndexSyncSummary",
    "OpenAIEmbeddingProvider",
    "SearchFilters",
    "VectorIndexStatus",
    "VectorSearchHit",
    "VectorSearchUnavailableError",
    "build_search_service",
    "ensure_vector_schema",
    "format_document_for_embedding",
    "get_default_embedding_model",
    "get_vector_index_status",
    "is_api_key_configured",
    "reciprocal_rank_fusion",
    "search_documents_vec",
    "serialize_float32",
    "sync_vector_index",
]
