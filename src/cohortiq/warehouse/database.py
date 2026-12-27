"""SQLite warehouse connection lifecycle, validation, and atomic publishing."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from cohortiq.warehouse.schema import CREATE_INDEXES_SQL, CREATE_TABLES_SQL


def open_build_connection(tmp_db_path: Path) -> sqlite3.Connection:
    """Create a fresh temporary SQLite database tuned for fast, safe bulk loading."""
    tmp_db_path.parent.mkdir(parents=True, exist_ok=True)
    if tmp_db_path.exists():
        tmp_db_path.unlink()

    conn = sqlite3.connect(str(tmp_db_path))
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = OFF;")
    conn.execute("PRAGMA synchronous = OFF;")
    conn.execute("PRAGMA temp_store = FILE;")
    conn.execute("PRAGMA cache_size = -64000;")  # ~64 MB page cache
    conn.executescript(CREATE_TABLES_SQL)
    return conn


def finalize_build(conn: sqlite3.Connection) -> dict[str, object]:
    """Create indexes, validate referential & SQLite integrity, and prepare for publish."""
    conn.executescript(CREATE_INDEXES_SQL)
    conn.execute("ANALYZE;")
    conn.commit()

    fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
    integrity_rows = conn.execute("PRAGMA integrity_check;").fetchall()
    integrity_ok = len(integrity_rows) == 1 and integrity_rows[0][0] == "ok"

    # Switch back to portable single-file durable mode before publishing.
    conn.execute("PRAGMA journal_mode = DELETE;")
    conn.execute("PRAGMA synchronous = FULL;")
    conn.commit()

    return {
        "foreign_key_violations": len(fk_violations),
        "integrity_check": "ok" if integrity_ok else str(integrity_rows[:5]),
        "integrity_ok": integrity_ok and len(fk_violations) == 0,
    }


def publish_database(tmp_db_path: Path, target_db_path: Path) -> int:
    """Atomically publish the validated temporary database to the target path."""
    target_db_path.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp_db_path, target_db_path)
    return target_db_path.stat().st_size


def open_readonly_connection(db_path: Path) -> sqlite3.Connection:
    """Open an existing warehouse database in read-only mode."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn
