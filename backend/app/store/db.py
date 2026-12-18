"""SQLite connection and capability helpers for AranPay's operational database."""

import sqlite3
from pathlib import Path


def has_fts5(conn: sqlite3.Connection) -> bool:
    """Return True if the active SQLite build includes FTS5."""
    rows = conn.execute("PRAGMA compile_options").fetchall()
    return any("ENABLE_FTS5" in row[0] for row in rows)


def try_load_sqlite_vec(conn: sqlite3.Connection) -> bool:
    """Attempt to load sqlite-vec into an open SQLite connection."""
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except (ImportError, sqlite3.Error, OSError):
        try:
            conn.enable_load_extension(False)
        except sqlite3.Error:
            pass
        return False


def connect_db(db_path: Path | str, *, load_vec: bool = False) -> sqlite3.Connection:
    """Open an operational SQLite connection with foreign keys and WAL mode enabled."""
    is_memory = str(db_path) == ":memory:"
    if not is_memory:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    if not is_memory:
        conn.execute("PRAGMA journal_mode = WAL;")

    if load_vec:
        try_load_sqlite_vec(conn)

    return conn
