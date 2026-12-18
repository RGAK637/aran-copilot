"""SQLite sqlite-vec (vec0) document indexing and cosine similarity search."""

import hashlib
import json
import re
import sqlite3
import struct
from collections.abc import Iterable, Sequence

from app.search.embeddings import DEFAULT_EMBEDDING_DIM, EmbeddingProvider
from app.search.models import (
    IndexSyncSummary,
    SearchFilters,
    VectorIndexStatus,
    VectorSearchHit,
)
from app.security.leakage import assert_no_leaks
from app.store.models import DocumentRecord
from app.store.repository import OperationalRepository, can_access_restricted, utc_now_iso

_VEC_DIM_RE = re.compile(r"float\[(\d+)\]", re.IGNORECASE)
_ISO_DATE_INT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


class VectorSearchUnavailableError(RuntimeError):
    """Raised when sqlite-vec is disabled, missing, empty, or fails at runtime."""

    def __init__(self, message: str, *, reason_code: str = "vector_unavailable") -> None:
        super().__init__(message)
        self.reason_code = reason_code


def serialize_float32(vector: Sequence[float]) -> bytes:
    """Pack a sequence of floats into little-endian IEEE 754 float32 bytes for sqlite-vec."""
    return struct.pack(f"<{len(vector)}f", *(float(x) for x in vector))


def parse_doc_date_int(doc_date: str) -> int:
    """Convert YYYY-MM-DD to sortable YYYYMMDD integer (0 when absent/unparseable)."""
    match = _ISO_DATE_INT_RE.match(doc_date.strip())
    if not match:
        return 0
    return int(f"{match.group(1)}{match.group(2)}{match.group(3)}")


def format_document_for_embedding(doc: DocumentRecord) -> str:
    """Build a canonical, masked document representation for vector embedding."""
    lines = [f"Title: {doc.title}", f"Type: {doc.doc_type}"]
    if doc.case_id:
        lines.append(f"Case: {doc.case_id}")
    if doc.merchant_id:
        lines.append(f"Merchant: {doc.merchant_id}")
    if doc.reason_code:
        lines.append(f"Reason: {doc.reason_code}")
    if doc.payment_method:
        lines.append(f"Method: {doc.payment_method}")
    lines.append(doc.text)
    return "\n".join(lines)


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _metadata_hash(doc: DocumentRecord) -> str:
    payload = json.dumps(
        {
            "restricted": bool(doc.restricted),
            "doc_type": doc.doc_type,
            "merchant_id": doc.merchant_id,
            "reason_code": doc.reason_code,
            "payment_method": doc.payment_method,
            "case_id": doc.case_id,
            "doc_date_int": parse_doc_date_int(doc.doc_date),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _get_docs_vec_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'docs_vec'"
    ).fetchone()
    return str(row[0]) if row and row[0] else ""


def _get_docs_vec_dimension(conn: sqlite3.Connection) -> int | None:
    sql = _get_docs_vec_sql(conn)
    if not sql:
        return None
    match = _VEC_DIM_RE.search(sql)
    return int(match.group(1)) if match else None


def _docs_vec_has_date_col(conn: sqlite3.Connection) -> bool:
    return "doc_date_int" in _get_docs_vec_sql(conn)


def ensure_vector_schema(
    conn: sqlite3.Connection,
    *,
    dimensions: int = DEFAULT_EMBEDDING_DIM,
    reset: bool = False,
) -> None:
    """Ensure docs_vec_meta and the sqlite-vec docs_vec virtual table exist."""
    if dimensions <= 0:
        raise ValueError("dimensions must be positive")

    if not reset and _table_exists(conn, "docs_vec"):
        existing_dim = _get_docs_vec_dimension(conn)
        if existing_dim is not None and existing_dim != dimensions:
            raise VectorSearchUnavailableError(
                f"Existing docs_vec dimension ({existing_dim}) does not match "
                f"provider dimension ({dimensions}). Pass reset=True to rebuild.",
                reason_code="vector_dimension_mismatch",
            )
        if not _docs_vec_has_date_col(conn):
            reset = True

    if reset:
        conn.execute("DROP TABLE IF EXISTS docs_vec")
        conn.execute("DROP TABLE IF EXISTS docs_vec_meta")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS docs_vec_meta (
            doc_id TEXT PRIMARY KEY REFERENCES documents(doc_id) ON DELETE CASCADE,
            content_sha256 TEXT NOT NULL,
            metadata_sha256 TEXT NOT NULL DEFAULT '',
            embedding_model TEXT NOT NULL,
            embedding_dim INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    meta_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(docs_vec_meta)").fetchall()
    }
    if "metadata_sha256" not in meta_cols:
        conn.execute(
            "ALTER TABLE docs_vec_meta ADD COLUMN metadata_sha256 TEXT NOT NULL DEFAULT ''"
        )

    conn.execute(
        f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS docs_vec USING vec0(
            doc_id TEXT PRIMARY KEY,
            restricted INTEGER,
            doc_type TEXT,
            merchant_id TEXT,
            reason_code TEXT,
            payment_method TEXT,
            case_id TEXT,
            doc_date_int INTEGER,
            embedding float[{int(dimensions)}] distance_metric=cosine
        )
        """
    )
    conn.commit()


def get_vector_index_status(
    repo: OperationalRepository,
    *,
    embedding_model: str = "",
    embedding_dim: int = DEFAULT_EMBEDDING_DIM,
) -> VectorIndexStatus:
    """Inspect sqlite-vec availability and document indexing coverage."""
    vec_ok = repo.is_vector_available()
    total_docs = int(repo.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])

    if not vec_ok or not _table_exists(repo.conn, "docs_vec"):
        return VectorIndexStatus(
            sqlite_vec_available=vec_ok,
            embedding_model=embedding_model,
            embedding_dim=embedding_dim,
            indexed_documents=0,
            total_documents=total_docs,
            stale_documents=total_docs,
        )

    actual_dim = _get_docs_vec_dimension(repo.conn) or embedding_dim
    indexed_docs = int(repo.conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0])
    stale_docs = max(0, total_docs - indexed_docs)

    if _table_exists(repo.conn, "docs_vec_meta"):
        meta_cols = {
            str(row[1])
            for row in repo.conn.execute("PRAGMA table_info(docs_vec_meta)").fetchall()
        }
        has_meta_hash = "metadata_sha256" in meta_cols
        meta_rows = {
            str(r["doc_id"]): (
                str(r["content_sha256"]),
                str(r["metadata_sha256"]) if has_meta_hash else "",
                str(r["embedding_model"]),
                int(r["embedding_dim"]),
            )
            for r in repo.conn.execute("SELECT * FROM docs_vec_meta").fetchall()
        }
        all_docs = repo.list_documents(actor_role="compliance_officer")
        stale_count = 0
        for doc in all_docs:
            formatted = format_document_for_embedding(doc)
            digest = _content_hash(formatted)
            meta_digest = _metadata_hash(doc)
            meta = meta_rows.get(doc.doc_id)
            if (
                meta is None
                or meta[0] != digest
                or meta[1] != meta_digest
                or meta[3] != actual_dim
                or (embedding_model and meta[2] != embedding_model)
            ):
                stale_count += 1
        stale_docs = stale_count

    return VectorIndexStatus(
        sqlite_vec_available=True,
        embedding_model=embedding_model,
        embedding_dim=actual_dim,
        indexed_documents=indexed_docs,
        total_documents=total_docs,
        stale_documents=stale_docs,
    )


def _upsert_docs_vec_row(
    conn: sqlite3.Connection,
    doc: DocumentRecord,
    *,
    content_sha256: str,
    metadata_sha256: str,
    embedding_model: str,
    embedding_dim: int,
    embedding_blob: bytes,
    now_iso: str,
) -> None:
    conn.execute("DELETE FROM docs_vec WHERE doc_id = ?", (doc.doc_id,))
    conn.execute(
        """
        INSERT INTO docs_vec (
            doc_id, restricted, doc_type, merchant_id,
            reason_code, payment_method, case_id, doc_date_int, embedding
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            doc.doc_id,
            int(doc.restricted),
            doc.doc_type,
            doc.merchant_id,
            doc.reason_code,
            doc.payment_method,
            doc.case_id,
            parse_doc_date_int(doc.doc_date),
            embedding_blob,
        ),
    )
    conn.execute(
        """
        INSERT INTO docs_vec_meta (
            doc_id, content_sha256, metadata_sha256, embedding_model, embedding_dim, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(doc_id) DO UPDATE SET
            content_sha256 = excluded.content_sha256,
            metadata_sha256 = excluded.metadata_sha256,
            embedding_model = excluded.embedding_model,
            embedding_dim = excluded.embedding_dim,
            updated_at = excluded.updated_at
        """,
        (doc.doc_id, content_sha256, metadata_sha256, embedding_model, embedding_dim, now_iso),
    )


def sync_vector_index(
    repo: OperationalRepository,
    provider: EmbeddingProvider,
    *,
    reset: bool = False,
    batch_size: int = 32,
    forbidden_values: Iterable[str] = (),
) -> IndexSyncSummary:
    """Idempotently embed masked documents into docs_vec and sync access/filter metadata."""
    if not repo.is_vector_available():
        raise VectorSearchUnavailableError(
            "Vector search is disabled or sqlite-vec is unavailable.",
            reason_code="vector_disabled",
        )

    ensure_vector_schema(repo.conn, dimensions=provider.dimensions, reset=reset)

    all_docs = repo.list_documents(actor_role="compliance_officer")
    doc_ids_present = {doc.doc_id for doc in all_docs}

    existing_vec_ids = {
        str(row[0]) for row in repo.conn.execute("SELECT doc_id FROM docs_vec").fetchall()
    }
    existing_meta = {
        str(row["doc_id"]): (
            str(row["content_sha256"]),
            str(row["metadata_sha256"]),
            str(row["embedding_model"]),
            int(row["embedding_dim"]),
        )
        for row in repo.conn.execute("SELECT * FROM docs_vec_meta").fetchall()
    }

    stale_orphan_ids = sorted((existing_vec_ids | set(existing_meta)) - doc_ids_present)
    to_embed: list[tuple[DocumentRecord, str, str, str]] = []
    metadata_only_updates: list[tuple[DocumentRecord, str, str, bytes]] = []
    skipped = 0

    for doc in all_docs:
        formatted = format_document_for_embedding(doc)
        digest = _content_hash(formatted)
        meta_digest = _metadata_hash(doc)
        meta = existing_meta.get(doc.doc_id)
        has_valid_vector = (
            not reset
            and doc.doc_id in existing_vec_ids
            and meta is not None
            and (meta[0], meta[2], meta[3]) == (digest, provider.model_name, provider.dimensions)
        )
        if has_valid_vector and meta is not None and meta[1] == meta_digest:
            skipped += 1
            continue
        if has_valid_vector:
            blob_row = repo.conn.execute(
                "SELECT embedding FROM docs_vec WHERE doc_id = ?",
                (doc.doc_id,),
            ).fetchone()
            if blob_row is not None and blob_row[0] is not None:
                metadata_only_updates.append((doc, digest, meta_digest, bytes(blob_row[0])))
                continue
        to_embed.append((doc, formatted, digest, meta_digest))

    embedded_rows: list[tuple[DocumentRecord, str, str, bytes]] = []
    forbidden = tuple(forbidden_values)
    for start in range(0, len(to_embed), max(1, batch_size)):
        batch = to_embed[start : start + max(1, batch_size)]
        texts = [item[1] for item in batch]
        assert_no_leaks(texts, forbidden_values=forbidden)
        vectors = provider.embed_texts(texts)
        if len(vectors) != len(batch):
            raise VectorSearchUnavailableError(
                f"Embedding count mismatch: expected {len(batch)}, got {len(vectors)}.",
                reason_code="embedding_unavailable",
            )
        for (doc, _formatted, digest, meta_digest), vec in zip(batch, vectors, strict=True):
            if len(vec) != provider.dimensions:
                raise VectorSearchUnavailableError(
                    f"Embedding dimension mismatch for {doc.doc_id}: "
                    f"expected {provider.dimensions}, got {len(vec)}.",
                    reason_code="vector_dimension_mismatch",
                )
            embedded_rows.append((doc, digest, meta_digest, serialize_float32(vec)))

    now = utc_now_iso()
    with repo.transaction():
        for orphan_id in stale_orphan_ids:
            repo.conn.execute("DELETE FROM docs_vec WHERE doc_id = ?", (orphan_id,))
            repo.conn.execute("DELETE FROM docs_vec_meta WHERE doc_id = ?", (orphan_id,))

        for doc, digest, meta_digest, blob in metadata_only_updates:
            _upsert_docs_vec_row(
                repo.conn,
                doc,
                content_sha256=digest,
                metadata_sha256=meta_digest,
                embedding_model=provider.model_name,
                embedding_dim=provider.dimensions,
                embedding_blob=blob,
                now_iso=now,
            )

        for doc, digest, meta_digest, blob in embedded_rows:
            _upsert_docs_vec_row(
                repo.conn,
                doc,
                content_sha256=digest,
                metadata_sha256=meta_digest,
                embedding_model=provider.model_name,
                embedding_dim=provider.dimensions,
                embedding_blob=blob,
                now_iso=now,
            )

    total_indexed = int(repo.conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0])
    return IndexSyncSummary(
        indexed=len(embedded_rows),
        skipped=skipped,
        metadata_updated=len(metadata_only_updates),
        deleted=len(stale_orphan_ids),
        total_indexed=total_indexed,
        embedding_model=provider.model_name,
        embedding_dim=provider.dimensions,
    )


def search_documents_vec(
    repo: OperationalRepository,
    query: str,
    provider: EmbeddingProvider,
    *,
    actor_role: str,
    filters: SearchFilters | None = None,
    limit: int = 10,
    forbidden_values: Iterable[str] = (),
) -> list[VectorSearchHit]:
    """Run cosine-distance KNN search in sqlite-vec with metadata and RBAC filters."""
    cleaned_query = query.strip()
    if not cleaned_query or limit <= 0:
        return []

    if not repo.is_vector_available():
        raise VectorSearchUnavailableError(
            "Vector search is disabled or sqlite-vec failed to load.",
            reason_code="vector_disabled",
        )

    if not _table_exists(repo.conn, "docs_vec"):
        raise VectorSearchUnavailableError(
            "Vector index table docs_vec has not been initialized.",
            reason_code="vector_index_unavailable",
        )

    if not _docs_vec_has_date_col(repo.conn):
        raise VectorSearchUnavailableError(
            "Vector index schema is outdated and needs re-indexing.",
            reason_code="vector_schema_outdated",
        )

    index_dim = _get_docs_vec_dimension(repo.conn)
    if index_dim is None or index_dim != provider.dimensions:
        raise VectorSearchUnavailableError(
            f"Vector index dimension ({index_dim}) does not match provider ({provider.dimensions}).",
            reason_code="vector_dimension_mismatch",
        )

    total_vec_rows = int(repo.conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0])
    if total_vec_rows == 0:
        raise VectorSearchUnavailableError(
            "Vector index docs_vec contains zero indexed documents.",
            reason_code="vector_index_unavailable",
        )

    assert_no_leaks([cleaned_query], forbidden_values=forbidden_values)
    query_vec = provider.embed_query(cleaned_query)
    if len(query_vec) != provider.dimensions:
        raise VectorSearchUnavailableError(
            f"Query embedding dimension mismatch: expected {provider.dimensions}, got {len(query_vec)}.",
            reason_code="vector_dimension_mismatch",
        )
    query_blob = serialize_float32(query_vec)

    active_filters = filters or SearchFilters()
    clauses = ["v.embedding MATCH ?", "v.k = ?"]
    params: list[object] = [query_blob, limit]

    if not can_access_restricted(actor_role):
        clauses.append("v.restricted = 0")
        clauses.append("d.restricted = 0")
    if active_filters.doc_type:
        clauses.append("v.doc_type = ?")
        params.append(active_filters.doc_type)
    if active_filters.merchant_id:
        clauses.append("v.merchant_id = ?")
        params.append(active_filters.merchant_id)
    if active_filters.reason_code:
        clauses.append("v.reason_code = ?")
        params.append(active_filters.reason_code)
    if active_filters.payment_method:
        clauses.append("v.payment_method = ?")
        params.append(active_filters.payment_method)
    if active_filters.case_id:
        clauses.append("v.case_id = ?")
        params.append(active_filters.case_id)
    if active_filters.date_from:
        date_from_int = parse_doc_date_int(active_filters.date_from)
        if date_from_int:
            clauses.append("v.doc_date_int >= ?")
            params.append(date_from_int)
        clauses.append("d.doc_date >= ?")
        params.append(active_filters.date_from)
    if active_filters.date_to:
        date_to_int = parse_doc_date_int(active_filters.date_to)
        if date_to_int:
            clauses.append("v.doc_date_int <= ?")
            params.append(date_to_int)
        clauses.append("d.doc_date <= ?")
        params.append(active_filters.date_to)

    params.append(limit)
    sql = f"""
        SELECT
            d.doc_id,
            d.doc_type,
            d.title,
            d.text,
            d.merchant_id,
            d.reason_code,
            d.payment_method,
            d.doc_date,
            d.case_id,
            d.untrusted_data,
            d.restricted,
            d.metadata_json,
            v.distance AS vec_distance
        FROM docs_vec v
        JOIN documents d ON d.doc_id = v.doc_id
        WHERE {' AND '.join(clauses)}
        ORDER BY v.distance ASC, d.doc_id ASC
        LIMIT ?
    """
    rows = repo.conn.execute(sql, params).fetchall()
    hits: list[VectorSearchHit] = []
    for row in rows:
        distance = float(row["vec_distance"])
        similarity = round(max(-1.0, min(1.0, 1.0 - distance)), 6)
        hits.append(
            VectorSearchHit(
                doc_id=str(row["doc_id"]),
                doc_type=str(row["doc_type"]),
                title=str(row["title"]),
                text=str(row["text"]),
                vec_distance=round(distance, 6),
                vec_similarity=similarity,
                merchant_id=str(row["merchant_id"]),
                reason_code=str(row["reason_code"]),
                payment_method=str(row["payment_method"]),
                doc_date=str(row["doc_date"]),
                case_id=str(row["case_id"]),
                untrusted_data=bool(row["untrusted_data"]),
                restricted=bool(row["restricted"]),
                metadata=json.loads(str(row["metadata_json"])),
            )
        )
    return hits
