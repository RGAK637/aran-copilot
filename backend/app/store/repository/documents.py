"""RBAC-enforced document retrieval and SQLite FTS5 keyword search."""

import sqlite3
from typing import TYPE_CHECKING

from app.store.models import DocumentRecord, SearchHit
from app.store.repository.base import (
    AccessDeniedError,
    can_access_restricted,
    row_to_document,
    sanitize_fts_query,
)

if TYPE_CHECKING:
    from app.store.models import AuditLogRecord


class DocumentsRepositoryMixin:
    """Repository methods for documents and FTS5 search with RBAC filtering."""

    _conn: sqlite3.Connection

    if TYPE_CHECKING:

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

    def get_document(
        self,
        doc_id: str,
        *,
        actor_role: str,
        actor_id: str = "unknown",
    ) -> DocumentRecord | None:
        row = self._conn.execute(
            "SELECT * FROM documents WHERE doc_id = ?",
            (doc_id,),
        ).fetchone()
        if not row:
            return None
        doc = row_to_document(row)
        if doc.restricted and not can_access_restricted(actor_role):
            self.append_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                event_type="ACCESS_DENIED",
                severity="MEDIUM",
                source="store.get_document",
                target_id=doc_id,
                detail=f"Role '{actor_role}' denied access to restricted document '{doc_id}'.",
            )
            raise AccessDeniedError(
                f"Role '{actor_role}' is not entitled to access restricted document '{doc_id}'."
            )
        return doc

    def list_documents(
        self,
        *,
        actor_role: str,
        doc_type: str | None = None,
        case_id: str | None = None,
        merchant_id: str | None = None,
        reason_code: str | None = None,
        payment_method: str | None = None,
    ) -> list[DocumentRecord]:
        clauses: list[str] = []
        params: list[object] = []

        if not can_access_restricted(actor_role):
            clauses.append("restricted = 0")
        if doc_type:
            clauses.append("doc_type = ?")
            params.append(doc_type)
        if case_id:
            clauses.append("case_id = ?")
            params.append(case_id)
        if merchant_id:
            clauses.append("merchant_id = ?")
            params.append(merchant_id)
        if reason_code:
            clauses.append("reason_code = ?")
            params.append(reason_code)
        if payment_method:
            clauses.append("payment_method = ?")
            params.append(payment_method)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM documents {where} ORDER BY doc_id ASC",
            params,
        ).fetchall()
        return [row_to_document(row) for row in rows]

    def search_documents_fts(
        self,
        query: str,
        *,
        actor_role: str,
        doc_type: str | None = None,
        merchant_id: str | None = None,
        reason_code: str | None = None,
        payment_method: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        case_id: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        """Run BM25 FTS5 keyword search with metadata and RBAC visibility filters."""
        fts_query = sanitize_fts_query(query)
        if not fts_query:
            return []

        clauses = ["docs_fts MATCH ?"]
        params: list[object] = [fts_query]

        if not can_access_restricted(actor_role):
            clauses.append("d.restricted = 0")
        if doc_type:
            clauses.append("d.doc_type = ?")
            params.append(doc_type)
        if merchant_id:
            clauses.append("d.merchant_id = ?")
            params.append(merchant_id)
        if reason_code:
            clauses.append("d.reason_code = ?")
            params.append(reason_code)
        if payment_method:
            clauses.append("d.payment_method = ?")
            params.append(payment_method)
        if date_from:
            clauses.append("d.doc_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("d.doc_date <= ?")
            params.append(date_to)
        if case_id:
            clauses.append("d.case_id = ?")
            params.append(case_id)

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
                snippet(docs_fts, 3, '[', ']', '...', 18) AS snippet,
                bm25(docs_fts) AS raw_bm25
            FROM docs_fts
            JOIN documents d ON d.rowid = docs_fts.rowid
            WHERE {' AND '.join(clauses)}
            ORDER BY raw_bm25 ASC
            LIMIT ?
        """
        rows = self._conn.execute(sql, params).fetchall()
        # SQLite bm25() returns negative values where more negative = better match; invert for clarity.
        return [
            SearchHit(
                doc_id=str(row["doc_id"]),
                doc_type=str(row["doc_type"]),
                title=str(row["title"]),
                snippet=str(row["snippet"] or row["text"][:160]),
                text=str(row["text"]),
                bm25_score=round(-float(row["raw_bm25"]), 6),
                merchant_id=str(row["merchant_id"]),
                reason_code=str(row["reason_code"]),
                payment_method=str(row["payment_method"]),
                doc_date=str(row["doc_date"]),
                case_id=str(row["case_id"]),
                untrusted_data=bool(row["untrusted_data"]),
                restricted=bool(row["restricted"]),
            )
            for row in rows
        ]
