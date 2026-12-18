"""Operational SQLite store package for AranPay."""

from app.store.db import connect_db, has_fts5, try_load_sqlite_vec
from app.store.loader import StoreSeedSummary, seed_from_masked_dir
from app.store.repository import (
    RESTRICTED_DOC_ROLES,
    AccessDeniedError,
    ConcurrentTransitionError,
    OperationalRepository,
    can_access_restricted,
)
from app.store.schema import init_operational_schema

__all__ = [
    "RESTRICTED_DOC_ROLES",
    "AccessDeniedError",
    "ConcurrentTransitionError",
    "OperationalRepository",
    "StoreSeedSummary",
    "can_access_restricted",
    "connect_db",
    "has_fts5",
    "init_operational_schema",
    "seed_from_masked_dir",
    "try_load_sqlite_vec",
]
