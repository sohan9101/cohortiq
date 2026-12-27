"""End-to-end CohortIQ Phase 1 ETL pipeline orchestration (SQLite)."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from cohortiq.etl.audit import AuditRecorder, save_etl_reports
from cohortiq.etl.ingestion import (
    ingest_conditions,
    ingest_medications,
    ingest_observations,
    ingest_patients,
)
from cohortiq.etl.normalization import MedicationNormalizer, ObservationNormalizer
from cohortiq.etl.privacy import (
    EXCLUDED_SOURCE_FIELDS,
    UUID_PATTERN,
    Pseudonymizer,
)
from cohortiq.profiler import _get_process_memory_mb
from cohortiq.warehouse.database import (
    finalize_build,
    open_build_connection,
    publish_database,
)
from cohortiq.warehouse.schema import SCHEMA_VERSION

FORBIDDEN_WAREHOUSE_COLUMNS: frozenset[str] = frozenset(
    {
        "ID",
        "PATIENT",
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "BIRTHPLACE",
        "ADDRESS",
        "CITY",
        "COUNTY",
        "ZIP",
        "LAT",
        "LON",
        "ENCOUNTER",
        "PAYER",
    }
)


def _validate_warehouse_privacy(conn: sqlite3.Connection) -> dict[str, Any]:
    """Verify no direct-identifier columns or UUID strings exist in warehouse tables."""
    present_forbidden: list[str] = []
    for table in ("patients", "conditions", "medications", "observations"):
        cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table});").fetchall()]
        for c in cols:
            if c.upper() in FORBIDDEN_WAREHOUSE_COLUMNS:
                present_forbidden.append(f"{table}.{c}")

    # Sample/check patient_key across all rows of patients table (small, exact check).
    raw_uuid_hits = 0
    for (pk,) in conn.execute("SELECT patient_key FROM patients;"):
        if UUID_PATTERN.search(str(pk)):
            raw_uuid_hits += 1

    # Check audit_events detail/code strings do not contain UUID patterns.
    for code, detail in conn.execute("SELECT code, detail FROM audit_events;"):
        if code and UUID_PATTERN.search(str(code)):
            raw_uuid_hits += 1
        if detail and UUID_PATTERN.search(str(detail)):
            raw_uuid_hits += 1

    return {
        "direct_identifier_columns_present": present_forbidden,
        "raw_patient_uuids_found_in_warehouse": raw_uuid_hits,
        "excluded_source_fields": {k: list(v) for k, v in EXCLUDED_SOURCE_FIELDS.items()},
    }


def run_etl_pipeline(
    *,
    data_dir: Path,
    db_path: Path,
    reports_dir: Path | None = None,
    key_path: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Build, validate, reconcile, and atomically publish the CohortIQ SQLite warehouse."""
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Input data directory does not exist: {data_dir}")

    t_start = time.perf_counter()
    started_at = datetime.now(timezone.utc).isoformat()
    run_id = uuid.uuid4().hex
    pseudonymizer = Pseudonymizer.from_env_or_file(key_path=key_path)

    tmp_db_path = db_path.parent / f".{db_path.name}.tmp.{os.getpid()}"
    conn = open_build_connection(tmp_db_path)

    try:
        conn.execute(
            """
            INSERT INTO pipeline_runs (
                run_id, schema_version, started_at_utc, status,
                data_dir_label, pseudonym_key_source
            ) VALUES (?, ?, ?, ?, ?, ?);
            """,
            (
                run_id,
                SCHEMA_VERSION,
                started_at,
                "running",
                data_dir.name,
                pseudonymizer.source_label,
            ),
        )
        conn.commit()

        audit = AuditRecorder(conn=conn, run_id=run_id)
        med_normalizer = MedicationNormalizer()
        obs_normalizer = ObservationNormalizer()

        valid_patient_keys, t_pat = ingest_patients(
            conn=conn,
            data_dir=data_dir,
            run_id=run_id,
            pseudonymizer=pseudonymizer,
            audit=audit,
            progress_cb=progress_cb,
        )
        t_cond = ingest_conditions(
            conn=conn,
            data_dir=data_dir,
            run_id=run_id,
            pseudonymizer=pseudonymizer,
            valid_patient_keys=valid_patient_keys,
            audit=audit,
            progress_cb=progress_cb,
        )
        t_med = ingest_medications(
            conn=conn,
            data_dir=data_dir,
            run_id=run_id,
            pseudonymizer=pseudonymizer,
            valid_patient_keys=valid_patient_keys,
            normalizer=med_normalizer,
            audit=audit,
            progress_cb=progress_cb,
        )
        t_obs = ingest_observations(
            conn=conn,
            data_dir=data_dir,
            run_id=run_id,
            pseudonymizer=pseudonymizer,
            valid_patient_keys=valid_patient_keys,
            normalizer=obs_normalizer,
            audit=audit,
            progress_cb=progress_cb,
        )

        # Enforce exact reconciliation invariant across every table before publishing.
        audit.assert_all_reconciled()
        totals = audit.totals()

        # Verify SQLite integrity, foreign keys, and warehouse privacy invariants.
        integrity = finalize_build(conn)
        if not integrity["integrity_ok"]:
            raise RuntimeError(f"Warehouse integrity validation failed: {integrity}")

        privacy_check = _validate_warehouse_privacy(conn)
        if privacy_check["direct_identifier_columns_present"]:
            raise RuntimeError(
                "Privacy validation failed — forbidden columns present: "
                f"{privacy_check['direct_identifier_columns_present']}"
            )
        if privacy_check["raw_patient_uuids_found_in_warehouse"] != 0:
            raise RuntimeError("Privacy validation failed — raw UUID detected in warehouse.")

        finished_at = datetime.now(timezone.utc).isoformat()
        elapsed = round(time.perf_counter() - t_start, 3)
        mem = _get_process_memory_mb()

        med_cov = med_normalizer.coverage_summary()
        lab_sum = obs_normalizer.summary()

        # Persist run metadata before closing and atomically replacing db_path.
        notes_payload = {
            "medication_normalization": {
                "row_coverage_pct": med_cov["row_coverage_pct"],
                "code_coverage_pct": med_cov["code_coverage_pct"],
                "metformin_rows": med_cov["metformin_rows"],
            },
            "laboratory_normalization": {
                "total_unit_conversions": lab_sum["total_unit_conversions"],
                "total_quarantined_units": lab_sum["total_quarantined_units"],
                "total_sentinel_null_units": lab_sum["total_sentinel_null_units"],
                "total_redacted_text_observations": lab_sum["total_redacted_text_observations"],
            },
        }
        conn.execute(
            """
            UPDATE pipeline_runs
            SET finished_at_utc = ?,
                status = ?,
                source_rows_total = ?,
                accepted_rows_total = ?,
                rejected_rows_total = ?,
                duplicate_rows_removed = ?,
                corrected_rows_total = ?,
                elapsed_seconds = ?,
                peak_rss_mb = ?,
                notes_json = ?
            WHERE run_id = ?;
            """,
            (
                finished_at,
                "completed",
                totals["source_rows_total"],
                totals["accepted_rows_total"],
                totals["rejected_rows_total"],
                totals["duplicate_rows_removed"],
                totals["corrected_rows_total"],
                elapsed,
                mem.get("peak_rss_mb"),
                json.dumps(notes_payload),
                run_id,
            ),
        )
        conn.commit()
        conn.close()
        conn = None  # type: ignore[assignment]

        db_size_bytes = publish_database(tmp_db_path, db_path)

        # Update published file size in pipeline_runs cleanly.
        pub_conn = sqlite3.connect(str(db_path))
        try:
            pub_conn.execute(
                "UPDATE pipeline_runs SET db_size_bytes = ? WHERE run_id = ?;",
                (db_size_bytes, run_id),
            )
            pub_conn.commit()
        finally:
            pub_conn.close()

        summary: dict[str, Any] = {
            "run_id": run_id,
            "schema_version": SCHEMA_VERSION,
            "status": "completed",
            "started_at_utc": started_at,
            "finished_at_utc": finished_at,
            "all_reconciled": True,
            "totals": totals,
            "tables": {k: v.to_dict() for k, v in audit.tables.items()},
            "medication_normalization": med_cov,
            "laboratory_normalization": lab_sum,
            "integrity": integrity,
            "privacy": {
                "pseudonym_key_source": pseudonymizer.source_label,
                "pseudonymization_note": (
                    "HMAC-SHA256 pseudonymization is NOT equivalent to complete anonymization. "
                    "Restricted local warehouse retains birth_date for exact age calculations; "
                    "never expose individual records or pseudonyms in public outputs."
                ),
                **privacy_check,
            },
            "performance": {
                "elapsed_seconds": elapsed,
                "per_table_seconds": {
                    "patients": t_pat,
                    "conditions": t_cond,
                    "medications": t_med,
                    "observations": t_obs,
                },
                "peak_rss_mb": mem.get("peak_rss_mb"),
                "current_rss_mb": mem.get("current_rss_mb"),
                "db_size_bytes": db_size_bytes,
                "db_size_mb": round(db_size_bytes / (1024 * 1024), 2),
            },
        }

        if reports_dir is not None:
            json_path, md_path = save_etl_reports(summary, reports_dir)
            summary["reports"] = {"json_path": str(json_path), "markdown_path": str(md_path)}

        return summary
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if tmp_db_path.exists():
            try:
                tmp_db_path.unlink()
            except OSError:
                pass
        raise
