"""Allowlisted, privacy-safe warehouse metadata and aggregate report loader."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from cohortiq.research.privacy_guard import MIN_COHORT_SIZE, apply_cohort_threshold
from cohortiq.warehouse.database import open_readonly_connection
from cohortiq.warehouse.schema import SCHEMA_VERSION, WAREHOUSE_TABLES


def _load_json_object(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _safe_int(val: Any) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
    return None


def _safe_float(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return round(float(val), 2)
    return None


def _safe_str(val: Any, max_len: int = 80) -> str | None:
    if isinstance(val, str):
        cleaned = val.strip()
        if cleaned and len(cleaned) <= max_len:
            return cleaned
    return None


def _get_latest_pipeline_run(db_path: Path) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = open_readonly_connection(db_path)
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        if not set(WAREHOUSE_TABLES).issubset(tables):
            return {"_missing_tables": True}
        row = conn.execute(
            """
            SELECT
                run_id, schema_version, status, finished_at_utc,
                source_rows_total, accepted_rows_total, rejected_rows_total,
                duplicate_rows_removed, corrected_rows_total,
                elapsed_seconds, peak_rss_mb, db_size_bytes
            FROM pipeline_runs
            ORDER BY started_at_utc DESC
            LIMIT 1;
            """
        ).fetchone()
        if row is None:
            return None
        return {
            "run_id": str(row[0]),
            "schema_version": str(row[1]),
            "status": str(row[2]),
            "finished_at_utc": str(row[3]) if row[3] is not None else None,
            "source_rows_total": int(row[4]),
            "accepted_rows_total": int(row[5]),
            "rejected_rows_total": int(row[6]),
            "duplicate_rows_removed": int(row[7]),
            "corrected_rows_total": int(row[8]),
            "elapsed_seconds": _safe_float(row[9]),
            "peak_rss_mb": _safe_float(row[10]),
            "db_size_bytes": _safe_int(row[11]),
        }
    except sqlite3.Error:
        return {"_db_error": True}
    finally:
        if conn is not None:
            conn.close()


def get_health_status(db_path: Path) -> tuple[int, dict[str, Any]]:
    """Return safe health and schema-compatibility status (no paths or stack traces)."""
    run = _get_latest_pipeline_run(db_path)
    if run is None or run.get("_missing_tables") or run.get("_db_error"):
        return 503, {
            "status": "unavailable",
            "warehouse_ready": False,
            "schema_compatible": False,
            "message": "Warehouse database is unavailable or incomplete.",
        }
    compatible = run["schema_version"] == SCHEMA_VERSION and run["status"] == "completed"
    code = 200 if compatible else 503
    return code, {
        "status": "ok" if compatible else "degraded",
        "warehouse_ready": True,
        "schema_compatible": compatible,
        "schema_version": run["schema_version"],
        "expected_schema_version": SCHEMA_VERSION,
    }


def get_overview_payload(db_path: Path, reports_dir: Path) -> tuple[int, dict[str, Any]]:
    """Return safe aggregate warehouse/ETL overview clearly separating records vs patients."""
    run = _get_latest_pipeline_run(db_path)
    if run is None or run.get("_missing_tables") or run.get("_db_error"):
        return 503, {
            "status": "unavailable",
            "message": "Warehouse database is unavailable.",
        }

    # Fetch table record counts and distinct patient count (threshold-gated).
    conn: sqlite3.Connection | None = None
    try:
        conn = open_readonly_connection(db_path)
        record_counts = {
            "conditions": int(conn.execute("SELECT COUNT(*) FROM conditions;").fetchone()[0]),
            "medications": int(conn.execute("SELECT COUNT(*) FROM medications;").fetchone()[0]),
            "observations": int(conn.execute("SELECT COUNT(*) FROM observations;").fetchone()[0]),
        }
        raw_patient_count = int(conn.execute("SELECT COUNT(*) FROM patients;").fetchone()[0])
    except sqlite3.Error:
        return 503, {
            "status": "unavailable",
            "message": "Warehouse metadata could not be read.",
        }
    finally:
        if conn is not None:
            conn.close()

    verification_status = _summarize_verification(reports_dir, current_run_id=run["run_id"])
    db_bytes = run["db_size_bytes"]
    return 200, {
        "status": "ok",
        "schema_version": run["schema_version"],
        "pipeline_status": run["status"],
        "etl_reconciliation_records": {
            "source_rows_total": run["source_rows_total"],
            "accepted_rows_total": run["accepted_rows_total"],
            "rejected_rows_total": run["rejected_rows_total"],
            "duplicate_rows_removed": run["duplicate_rows_removed"],
            "corrected_rows_total": run["corrected_rows_total"],
            "reconciled": (
                run["source_rows_total"]
                == run["accepted_rows_total"]
                + run["rejected_rows_total"]
                + run["duplicate_rows_removed"]
            ),
        },
        "warehouse_counts": {
            "distinct_patients": apply_cohort_threshold(raw_patient_count),
            "clinical_record_counts": record_counts,
            "note": (
                "clinical_record_counts represent accepted event rows, NOT distinct patient counts. "
                "distinct_patients is subject to the minimum cohort threshold."
            ),
        },
        "pipeline_performance": {
            "elapsed_seconds": run["elapsed_seconds"],
            "peak_rss_mb": run["peak_rss_mb"],
            "db_size_mb": round(db_bytes / (1024 * 1024), 2) if db_bytes is not None else None,
        },
        "verification_status": verification_status["report_status"],
        "eligible_sets_agree": verification_status["agreement"]["eligible_sets_agree"],
    }


def get_quality_payload(reports_dir: Path) -> tuple[int, dict[str, Any]]:
    """Return strictly allowlisted ETL reconciliation, normalization, and quarantine metrics."""
    raw = _load_json_object(reports_dir / "etl_summary.json")
    if raw is None:
        return 200, {
            "status": "unavailable",
            "message": "Aggregate ETL quality report is not available.",
        }

    tables_out: dict[str, Any] = {}
    raw_tables = raw.get("tables")
    if isinstance(raw_tables, dict):
        for tname in ("patients", "conditions", "medications", "observations"):
            t = raw_tables.get(tname)
            if not isinstance(t, dict):
                continue
            tables_out[tname] = {
                "source_rows": _safe_int(t.get("source_rows")),
                "accepted_rows": _safe_int(t.get("accepted_rows")),
                "rejected_rows": _safe_int(t.get("rejected_rows")),
                "duplicate_rows_removed": _safe_int(t.get("duplicate_rows_removed")),
                "corrected_rows": _safe_int(t.get("corrected_rows")),
                "reconciled": bool(t.get("reconciled")) if isinstance(t.get("reconciled"), bool) else None,
            }

    med_raw = raw.get("medication_normalization") if isinstance(raw.get("medication_normalization"), dict) else {}
    lab_raw = raw.get("laboratory_normalization") if isinstance(raw.get("laboratory_normalization"), dict) else {}

    conversions_out = []
    if isinstance(lab_raw.get("unit_conversions"), list):
        for item in lab_raw["unit_conversions"]:
            if not isinstance(item, dict):
                continue
            conversions_out.append(
                {
                    "code": _safe_str(item.get("code"), 32),
                    "from_unit": _safe_str(item.get("from_unit"), 32),
                    "to_unit": _safe_str(item.get("to_unit"), 32),
                    "row_count": _safe_int(item.get("row_count")),
                }
            )

    quarantines_out = []
    if isinstance(lab_raw.get("quarantined_units"), list):
        for item in lab_raw["quarantined_units"]:
            if not isinstance(item, dict):
                continue
            quarantines_out.append(
                {
                    "code": _safe_str(item.get("code"), 32),
                    "unit": _safe_str(item.get("unit"), 32),
                    "reason_code": _safe_str(item.get("reason_code"), 64),
                    "row_count": _safe_int(item.get("row_count")),
                }
            )

    return 200, {
        "status": "ok",
        "schema_version": _safe_str(raw.get("schema_version"), 16),
        "all_reconciled": bool(raw.get("all_reconciled")) if isinstance(raw.get("all_reconciled"), bool) else None,
        "tables": tables_out,
        "medication_normalization": {
            "mapped_rows": _safe_int(med_raw.get("mapped_rows")),
            "ingredient_match_rows": _safe_int(med_raw.get("ingredient_match_rows")),
            "unmapped_rows": _safe_int(med_raw.get("unmapped_rows")),
            "row_coverage_pct": _safe_float(med_raw.get("row_coverage_pct")),
            "distinct_mapped_codes": _safe_int(med_raw.get("distinct_mapped_codes")),
            "distinct_unmapped_codes": _safe_int(med_raw.get("distinct_unmapped_codes")),
            "code_coverage_pct": _safe_float(med_raw.get("code_coverage_pct")),
        },
        "laboratory_normalization": {
            "total_unit_conversions": _safe_int(lab_raw.get("total_unit_conversions")),
            "total_quarantined_units": _safe_int(lab_raw.get("total_quarantined_units")),
            "total_sentinel_null_units": _safe_int(lab_raw.get("total_sentinel_null_units")),
            "total_redacted_text_observations": _safe_int(lab_raw.get("total_redacted_text_observations")),
            "hba1c_below_typical_range_flagged_count": _safe_int(
                lab_raw.get("hba1c_below_typical_range_flagged_count")
            ),
            "unit_conversions": conversions_out,
            "quarantined_units": quarantines_out,
        },
    }


def _summarize_verification(reports_dir: Path, *, current_run_id: str | None) -> dict[str, Any]:
    raw = _load_json_object(reports_dir / "research_verification.json")
    if raw is None:
        return {
            "status": "unavailable",
            "report_status": "unavailable",
            "agreement": {"eligible_sets_agree": None},
            "message": "Independent verification report is not available.",
        }

    report_run_id = _safe_str(raw.get("warehouse_run_id"), 64)
    if current_run_id and report_run_id and report_run_id == current_run_id:
        report_status = "current"
    else:
        report_status = "historical_or_unverified"

    def _safe_gated(section: Any) -> dict[str, Any]:
        if not isinstance(section, dict):
            return {"status": "suppressed", "count": None}
        raw_count = _safe_int(section.get("count"))
        status = section.get("status")
        if status != "released" or raw_count is None:
            return apply_cohort_threshold(0)
        return apply_cohort_threshold(raw_count)

    primary = _safe_gated(raw.get("primary_sql"))
    indep = _safe_gated(raw.get("independent_raw_csv"))
    agr = raw.get("agreement") if isinstance(raw.get("agreement"), dict) else {}
    agree_val = agr.get("eligible_sets_agree")
    sets_agree = bool(agree_val) if isinstance(agree_val, bool) else None

    return {
        "status": "ok",
        "report_status": report_status,
        "privacy_threshold": MIN_COHORT_SIZE,
        "primary_sql": primary,
        "independent_raw_csv": indep,
        # Intentionally omit small patient-set difference counts.
        "agreement": {
            "eligible_sets_agree": sets_agree,
        },
    }


def get_verification_payload(db_path: Path, reports_dir: Path) -> tuple[int, dict[str, Any]]:
    """Return approved independent verification summary with threshold suppression."""
    run = _get_latest_pipeline_run(db_path)
    current_run_id = (
        run["run_id"]
        if run and not run.get("_missing_tables") and not run.get("_db_error")
        else None
    )
    return 200, _summarize_verification(reports_dir, current_run_id=current_run_id)


def get_privacy_payload() -> dict[str, Any]:
    """Return static privacy policy, threat model, and non-compliance disclaimer."""
    return {
        "status": "ok",
        "minimum_cohort_size": MIN_COHORT_SIZE,
        "suppression_policy": (
            "Cohort counts from 0 through 9 return an identical generic suppressed response "
            "without revealing whether the count is zero or exposing timing/metadata."
        ),
        "pseudonymization_policy": (
            "Direct patient identifiers are replaced with domain-separated HMAC-SHA256 pseudonyms "
            "keyed by a local secret stored outside Git. Pseudonymization is NOT equivalent to "
            "complete anonymization."
        ),
        "excluded_identifiers": [
            "original_patient_ids",
            "names_and_name_components",
            "ssn",
            "driver_license_numbers",
            "passport_numbers",
            "address_city_county_zip",
            "geographic_coordinates",
            "encounter_ids",
            "payer_ids",
            "unrestricted_free_text_observations",
        ],
        "restricted_local_fields": [
            "birth_date (retained locally in warehouse only for exact calendar-age calculation; never exposed via API)"
        ],
        "access_policy": (
            "Read-only SQLite connections per request, parameterized SQL only, loopback-only local "
            "demonstration binding, no patient-level endpoints, no arbitrary SQL or query plans."
        ),
        "known_limitations": [
            "Threshold suppression does not prevent repeated-query differencing attacks across overlapping cohorts.",
            "Response timing side channels are not padded in this local demonstration server.",
            "Authentication and authorization are omitted for local loopback demo use and are required for production or multi-user deployments.",
            "This platform is a hackathon demonstration and does NOT claim HIPAA, GDPR, or production healthcare compliance.",
        ],
        "recommended_future_mitigations": [
            "Query-history auditing and overlap/differencing detection",
            "Complementary suppression across related cells and presets",
            "Minimum cohort-overlap (query-set-size) controls",
            "Differential privacy / per-researcher privacy budgets",
            "Strong authentication, RBAC, and TLS termination in multi-user deployments",
        ],
    }
