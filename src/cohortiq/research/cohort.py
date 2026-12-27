"""Read-only SQLite cohort query executor for CohortIQ Phase 2."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from cohortiq.research.models import CohortQuerySpec
from cohortiq.research.privacy_guard import build_safe_result, safe_error_message
from cohortiq.research.query_builder import (
    build_cohort_count_sql,
    build_cohort_explanation,
    build_eligible_patients_sql,
)
from cohortiq.warehouse.database import open_readonly_connection


def execute_cohort_query(
    db_path: Path,
    spec: CohortQuerySpec,
    *,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Execute a validated cohort count query in read-only mode with privacy suppression."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Warehouse database not found: {db_path}")

    sql, params = build_cohort_count_sql(spec)
    explanation = build_cohort_explanation(spec)
    t0 = time.perf_counter()
    deadline = (t0 + timeout_seconds) if timeout_seconds is not None and timeout_seconds > 0 else None

    conn: sqlite3.Connection | None = None
    try:
        conn = open_readonly_connection(db_path)
        if deadline is not None:
            conn.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 10_000)
        row = conn.execute(sql, params).fetchone()
        raw_count = int(row[0]) if row and row[0] is not None else 0
    except sqlite3.Error as exc:
        # Never expose raw SQL errors or source values to callers.
        raise RuntimeError(safe_error_message()) from exc
    finally:
        if conn is not None:
            conn.close()

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return build_safe_result(
        query_name=spec.name,
        raw_count=raw_count,
        explanation=explanation,
        elapsed_ms=elapsed_ms,
    )


def explain_query_plan(db_path: Path, spec: CohortQuerySpec) -> list[str]:
    """Return SQLite EXPLAIN QUERY PLAN lines for performance review (no row data)."""
    sql, params = build_cohort_count_sql(spec)
    conn = open_readonly_connection(db_path)
    try:
        rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
        return [str(r[3]) for r in rows]
    finally:
        conn.close()


def _fetch_eligible_patient_keys_internal(db_path: Path, spec: CohortQuerySpec) -> set[str]:
    """INTERNAL ONLY: return eligible pseudonymous `patient_key` set for tests/verification.

    Never call this from researcher-facing APIs, CLI outputs, or public reports.
    """
    sql, params = build_eligible_patients_sql(spec)
    conn = open_readonly_connection(db_path)
    try:
        return {str(row[0]) for row in conn.execute(sql, params).fetchall()}
    finally:
        conn.close()
