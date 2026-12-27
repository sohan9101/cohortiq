"""Isolated execution engine for CohortIQ Pipeline Resilience Lab (Phase 5.1).

Isolation guarantees:
- Every run creates a brand-new `tempfile.TemporaryDirectory`, ephemeral SQLite DB,
  and ephemeral HMAC key.
- Never opens, reads, writes, or references `data/raw/`, `data/processed/cohortiq.db`,
  or `data/secrets/cohortiq_hmac.key`.
- Returns strictly allowlisted safe summaries (no temp paths, no patient IDs,
  no pseudonyms, no raw rows, no SQL statements, no raw free-text markers).
"""

from __future__ import annotations

import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from cohortiq.etl.pipeline import run_etl_pipeline
from cohortiq.etl.privacy import Pseudonymizer
from cohortiq.research.cohort import _fetch_eligible_patient_keys_internal, execute_cohort_query
from cohortiq.research.models import CohortQuerySpec
from cohortiq.research.presets import get_preset
from cohortiq.research.privacy_guard import SUPPRESSED_MESSAGE, assert_safe_research_output
from cohortiq.resilience.fixtures import (
    SYNTHETIC_REDACTION_MARKER,
    build_alternative_dataset_fixture,
    build_scenario_fixture,
)


@dataclass(frozen=True)
class ScenarioSpec:
    scenario_id: str
    title: str
    problem: str
    expected_behavior: str
    expected_audit_reasons: tuple[str, ...]
    target_table: str


SCENARIOS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec(
        scenario_id="invalid_calendar_date",
        title="Scenario A — Invalid Calendar Date",
        problem="Conditions CSV contains impossible non-leap-year date 2021-02-29 alongside a valid control row.",
        expected_behavior="Reject the malformed condition row, record START_INVALID_CALENDAR_DATE, and preserve the valid control row.",
        expected_audit_reasons=("START_INVALID_CALENDAR_DATE",),
        target_table="conditions",
    ),
    ScenarioSpec(
        scenario_id="unknown_patient_reference",
        title="Scenario B — Unknown Patient Reference",
        problem="Conditions CSV contains an orphan record referencing a nonexistent synthetic patient.",
        expected_behavior="Reject the orphan row, record UNKNOWN_PATIENT_REFERENCE, keep zero foreign-key violations, and preserve the valid control row.",
        expected_audit_reasons=("UNKNOWN_PATIENT_REFERENCE",),
        target_table="conditions",
    ),
    ScenarioSpec(
        scenario_id="exact_duplicate_observation",
        title="Scenario C — Exact Duplicate Observation",
        problem="Observations CSV contains two byte-identical valid HbA1c records plus a distinct control observation.",
        expected_behavior="Retain exactly one copy of the duplicated observation (plus control), remove 1 duplicate, and record EXACT_DUPLICATE_ROW.",
        expected_audit_reasons=("EXACT_DUPLICATE_ROW",),
        target_table="observations",
    ),
    ScenarioSpec(
        scenario_id="incompatible_lab_unit",
        title="Scenario D — Incompatible Laboratory Unit",
        problem="Observations CSV mixes eGFR (LOINC 33914-3) in mL/min with canonical mL/min/{1.73_m2}.",
        expected_behavior="Quarantine the incompatible mL/min row, record INCOMPATIBLE_UNIT_EGFR_ML_MIN, and retain the canonical row.",
        expected_audit_reasons=("INCOMPATIBLE_UNIT_EGFR_ML_MIN",),
        target_table="observations",
    ),
    ScenarioSpec(
        scenario_id="invalid_medication_interval",
        title="Scenario E — Invalid Medication Interval",
        problem="Medications CSV contains a prescription whose STOP calendar date precedes its START date.",
        expected_behavior="Preserve the prescription and valid START date, normalize invalid STOP to NULL, flag was_stop_corrected = 1, and record STOP_BEFORE_START.",
        expected_audit_reasons=("STOP_BEFORE_START",),
        target_table="medications",
    ),
    ScenarioSpec(
        scenario_id="literal_null_unit",
        title="Scenario F — Literal Null Unit Sentinel",
        problem="Observations CSV contains a text record with literal string 'null' in UNITS alongside a valid numeric control.",
        expected_behavior="Accept the row, normalize literal 'null' to SQL NULL with was_unit_sentinel = 1, and record UNIT_SENTINEL_NULL.",
        expected_audit_reasons=("UNIT_SENTINEL_NULL",),
        target_table="observations",
    ),
    ScenarioSpec(
        scenario_id="unknown_medication_code",
        title="Scenario G — Unknown Medication Code",
        problem="Medications CSV contains unmapped synthetic code 999888777 not matching any approved mapping or metformin.",
        expected_behavior="Accept without guessing a generic name (mapping_status = 'unmapped', generic_name = NULL, is_metformin = 0) and report it in medication coverage unmapped_codes (no row-level audit_events entry in current ETL policy).",
        expected_audit_reasons=("UNMAPPED_MEDICATION_SUMMARY",),
        target_table="medications",
    ),
    ScenarioSpec(
        scenario_id="non_allowlisted_free_text",
        title="Scenario H — Non-Allowlisted Free-Text Observation",
        problem="Observations CSV contains a harmless artificial free-text marker alongside an allowlisted smoking-status control.",
        expected_behavior="Redact the non-allowlisted value to NULL (is_value_redacted = 1), record NON_ALLOWLISTED_TEXT_VALUE, ensure the marker never appears in warehouse outputs, and preserve the allowlisted control.",
        expected_audit_reasons=("NON_ALLOWLISTED_TEXT_VALUE",),
        target_table="observations",
    ),
)

SCENARIO_MAP: dict[str, ScenarioSpec] = {s.scenario_id: s for s in SCENARIOS}


def list_scenarios() -> list[dict[str, Any]]:
    """Return allowlisted scenario definitions without execution results."""
    return [
        {
            "id": s.scenario_id,
            "title": s.title,
            "problem": s.problem,
            "expected_behavior": s.expected_behavior,
            "target_table": s.target_table,
        }
        for s in SCENARIOS
    ]


def _verify_scenario_outcome(
    spec: ScenarioSpec,
    db_path: Path,
    summary: dict[str, Any],
) -> tuple[bool, str, list[str]]:
    """Assert actual DB rows, audit_events, and summary match documented ETL policy."""
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        audit_reasons = sorted(
            {
                str(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT reason_code FROM audit_events WHERE source_table = ?;",
                    (spec.target_table,),
                ).fetchall()
            }
        )
        fk_violations = len(conn.execute("PRAGMA foreign_key_check;").fetchall())
        t = summary["tables"][spec.target_table]

        if spec.scenario_id == "invalid_calendar_date":
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 1
                and t["rejected_rows"] == 1
                and "START_INVALID_CALENDAR_DATE" in audit_reasons
            )
            msg = (
                "Rejected 1 invalid date row, preserved 1 valid control row, and recorded START_INVALID_CALENDAR_DATE."
                if ok
                else "Observed outcome did not match expected invalid-date rejection."
            )
            return ok, msg, audit_reasons

        if spec.scenario_id == "unknown_patient_reference":
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 1
                and t["rejected_rows"] == 1
                and fk_violations == 0
                and "UNKNOWN_PATIENT_REFERENCE" in audit_reasons
            )
            msg = (
                "Rejected 1 orphan record with 0 FK violations, preserved 1 valid control row, and recorded UNKNOWN_PATIENT_REFERENCE."
                if ok
                else "Observed outcome did not match expected orphan-patient rejection."
            )
            return ok, msg, audit_reasons

        if spec.scenario_id == "exact_duplicate_observation":
            obs_count = int(conn.execute("SELECT COUNT(*) FROM observations;").fetchone()[0])
            ok = (
                t["source_rows"] == 3
                and t["accepted_rows"] == 2
                and t["duplicate_rows_removed"] == 1
                and obs_count == 2
                and "EXACT_DUPLICATE_ROW" in audit_reasons
            )
            msg = (
                "Deduplicated 3 source rows to 2 unique accepted observations (1 duplicate removed) and recorded EXACT_DUPLICATE_ROW."
                if ok
                else "Observed outcome did not match expected exact-duplicate deduplication."
            )
            return ok, msg, audit_reasons

        if spec.scenario_id == "incompatible_lab_unit":
            remaining_units = [
                str(r[0])
                for r in conn.execute("SELECT unit_standardized FROM observations WHERE code = '33914-3';").fetchall()
            ]
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 1
                and t["rejected_rows"] == 1
                and remaining_units == ["mL/min/{1.73_m2}"]
                and "INCOMPATIBLE_UNIT_EGFR_ML_MIN" in audit_reasons
            )
            msg = (
                "Quarantined 1 incompatible eGFR mL/min row, kept canonical mL/min/{1.73_m2} row, and recorded INCOMPATIBLE_UNIT_EGFR_ML_MIN."
                if ok
                else "Observed outcome did not match expected incompatible-unit quarantine."
            )
            return ok, msg, audit_reasons

        if spec.scenario_id == "invalid_medication_interval":
            corrected_rows = conn.execute(
                "SELECT start_date, stop_date, was_stop_corrected FROM medications WHERE was_stop_corrected = 1;"
            ).fetchall()
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 2
                and t["corrected_rows"] == 1
                and corrected_rows == [("2020-06-15", None, 1)]
                and "STOP_BEFORE_START" in audit_reasons
            )
            msg = (
                "Preserved both prescriptions and valid START date, normalized invalid STOP to NULL, and recorded STOP_BEFORE_START."
                if ok
                else "Observed outcome did not match expected STOP < START correction."
            )
            return ok, msg, audit_reasons

        if spec.scenario_id == "literal_null_unit":
            sentinel_rows = conn.execute(
                "SELECT unit_raw, unit_standardized, was_unit_sentinel FROM observations WHERE code = '69453-9';"
            ).fetchall()
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 2
                and sentinel_rows == [(None, None, 1)]
                and "UNIT_SENTINEL_NULL" in audit_reasons
            )
            msg = (
                "Accepted both rows, normalized literal 'null' unit to SQL NULL (was_unit_sentinel = 1), and recorded UNIT_SENTINEL_NULL."
                if ok
                else "Observed outcome did not match expected literal-null-unit normalization."
            )
            return ok, msg, audit_reasons

        if spec.scenario_id == "unknown_medication_code":
            unmapped_rows = conn.execute(
                "SELECT generic_name, is_metformin, mapping_status FROM medications WHERE code = '999888777';"
            ).fetchall()
            med_cov = summary.get("medication_normalization", {})
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 2
                and unmapped_rows == [(None, 0, "unmapped")]
                and med_cov.get("unmapped_rows") == 1
                and med_cov.get("distinct_unmapped_codes") == 1
            )
            reasons = audit_reasons + (["UNMAPPED_MEDICATION_SUMMARY"] if med_cov.get("unmapped_rows") == 1 else [])
            msg = (
                "Accepted unmapped medication without guessing generic_name (mapping_status = 'unmapped', is_metformin = 0) and tracked it in medication_normalization.unmapped_codes summary (current ETL does not emit a row-level audit_events row for unmapped meds)."
                if ok
                else "Observed outcome did not match documented unmapped-medication policy."
            )
            return ok, msg, reasons

        if spec.scenario_id == "non_allowlisted_free_text":
            red_row = conn.execute(
                "SELECT value_text, is_value_redacted FROM observations WHERE code = '69453-9';"
            ).fetchone()
            ctrl_row = conn.execute(
                "SELECT value_text, is_value_redacted FROM observations WHERE code = '72166-2';"
            ).fetchone()
            marker_in_obs = conn.execute(
                "SELECT COUNT(*) FROM observations WHERE COALESCE(value_text, '') LIKE ?;",
                (f"%{SYNTHETIC_REDACTION_MARKER}%",),
            ).fetchone()[0]
            marker_in_audit = conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE COALESCE(detail, '') LIKE ? OR COALESCE(code, '') LIKE ?;",
                (f"%{SYNTHETIC_REDACTION_MARKER}%", f"%{SYNTHETIC_REDACTION_MARKER}%"),
            ).fetchone()[0]
            ok = (
                t["source_rows"] == 2
                and t["accepted_rows"] == 2
                and red_row == (None, 1)
                and ctrl_row == ("Never smoker", 0)
                and marker_in_obs == 0
                and marker_in_audit == 0
                and "NON_ALLOWLISTED_TEXT_VALUE" in audit_reasons
            )
            msg = (
                "Redacted non-allowlisted free text to NULL (marker absent from warehouse and audit tables), preserved allowlisted control, and recorded NON_ALLOWLISTED_TEXT_VALUE."
                if ok
                else "Observed outcome did not match expected free-text redaction policy."
            )
            return ok, msg, audit_reasons

        return False, "Unsupported scenario verification logic.", audit_reasons
    finally:
        conn.close()


def run_scenario(
    scenario_id: str,
    *,
    _hook_after_create: Callable[[Path], None] | None = None,
) -> dict[str, Any]:
    """Execute one allowlisted resilience scenario in a fully isolated temp directory."""
    spec = SCENARIO_MAP.get(scenario_id)
    if spec is None:
        raise KeyError(f"Unknown resilience scenario: {scenario_id}")

    t0 = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="cohortiq_resilience_") as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            db_path = root / "warehouse.db"
            key_path = root / "ephemeral.key"
            build_scenario_fixture(spec.scenario_id, raw_dir)
            if _hook_after_create is not None:
                _hook_after_create(root)

            summary = run_etl_pipeline(
                data_dir=raw_dir,
                db_path=db_path,
                reports_dir=None,
                key_path=key_path,
            )
            passed, actual_outcome, audit_reasons = _verify_scenario_outcome(spec, db_path, summary)
            tbl = summary["tables"][spec.target_table]
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            result: dict[str, Any] = {
                "scenario_id": spec.scenario_id,
                "title": spec.title,
                "status": "passed" if passed else "failed",
                "expected_behavior": spec.expected_behavior,
                "actual_outcome": actual_outcome,
                "audit_reasons": audit_reasons,
                "target_table": spec.target_table,
                "synthetic_metrics": {
                    "source_rows": tbl["source_rows"],
                    "accepted_rows": tbl["accepted_rows"],
                    "rejected_rows": tbl["rejected_rows"],
                    "duplicate_rows_removed": tbl["duplicate_rows_removed"],
                    "corrected_rows": tbl["corrected_rows"],
                    "reconciled": bool(tbl["reconciled"]),
                },
                "synthetic_elapsed_ms": elapsed_ms,
            }
            assert_safe_research_output(
                result,
                forbidden_tokens=(SYNTHETIC_REDACTION_MARKER, "SYN-CTRL-01", "SYN-CTRL-02", "SYN-ORPHAN-999"),
            )
            return result
    except Exception:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "scenario_id": spec.scenario_id,
            "title": spec.title,
            "status": "error",
            "expected_behavior": spec.expected_behavior,
            "actual_outcome": "Scenario execution encountered an internal error inside the isolated sandbox.",
            "audit_reasons": [],
            "target_table": spec.target_table,
            "synthetic_metrics": None,
            "synthetic_elapsed_ms": elapsed_ms,
        }


def run_all_scenarios() -> dict[str, Any]:
    """Execute all eight allowlisted resilience scenarios in isolated temp warehouses."""
    t0 = time.perf_counter()
    results = [run_scenario(s.scenario_id) for s in SCENARIOS]
    passed = sum(1 for r in results if r["status"] == "passed")
    failed = sum(1 for r in results if r["status"] == "failed")
    errored = sum(1 for r in results if r["status"] == "error")
    payload: dict[str, Any] = {
        "status": "ok",
        "mode": "all",
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "errored": errored,
            "synthetic_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        },
        "results": results,
    }
    assert_safe_research_output(
        payload,
        forbidden_tokens=(SYNTHETIC_REDACTION_MARKER, "SYN-CTRL-01", "SYN-CTRL-02", "SYN-ORPHAN-999"),
    )
    return payload


def run_alternative_dataset_validation() -> dict[str, Any]:
    """Validate ETL + research engine reusability on an independent synthetic dataset."""
    checks: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="cohortiq_alt_dataset_") as tmp:
        root = Path(tmp)
        raw_dir = root / "raw"
        db_path = root / "alt.db"
        key_path = root / "ephemeral.key"
        build_alternative_dataset_fixture(raw_dir)

        s1 = run_etl_pipeline(data_dir=raw_dir, db_path=db_path, reports_dir=None, key_path=key_path)
        checks["all_four_files_reconciled"] = bool(s1["all_reconciled"])
        checks["referential_integrity_ok"] = s1["integrity"]["foreign_key_violations"] == 0
        checks["invalid_date_rejected"] = s1["tables"]["conditions"]["rejected_rows"] == 1
        checks["incompatible_egfr_quarantined"] = s1["tables"]["observations"]["rejected_rows"] == 1
        checks["duplicate_observation_removed"] = s1["tables"]["observations"]["duplicate_rows_removed"] == 1
        checks["unmapped_medication_accepted"] = s1["medication_normalization"]["unmapped_rows"] == 1

        # Capture pseudonym set from run 1
        c1 = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            keys1 = {str(r[0]) for r in c1.execute("SELECT patient_key FROM patients;").fetchall()}
        finally:
            c1.close()

        # Verify mandatory query & suppression boundaries against independently expected counts.
        mandatory_spec = get_preset("mandatory")
        m_pub = execute_cohort_query(db_path, mandatory_spec)
        checks["mandatory_count_exact_10_released"] = m_pub["status"] == "released" and m_pub["count"] == 10

        # Confirm exact expected eligible cohort size and individual boundary conditions
        # via internal pseudonymized keys (never returned or logged).
        m_keys = _fetch_eligible_patient_keys_internal(db_path, mandatory_spec)
        alt_pseud = Pseudonymizer.from_env_or_file(key_path=key_path, env_var="__COHORTIQ_EPHEMERAL_UNUSED__")
        expected_ids = ["ALT-PT-00", "ALT-PT-04", *(f"ALT-PT-{i:02d}" for i in range(5, 13))]
        expected_keys = {alt_pseud.pseudonymize(pid, domain="patient") for pid in expected_ids}
        checks["mandatory_distinct_no_double_count"] = len(m_keys) == 10
        checks["exact_eligible_set_matches_expected"] = m_keys == expected_keys
        checks["age_exact_18_included"] = alt_pseud.pseudonymize("ALT-PT-00", domain="patient") in m_keys
        checks["age_under_18_first_med_excluded"] = alt_pseud.pseudonymize("ALT-PT-01", domain="patient") not in m_keys
        checks["hba1c_exact_5_7_excluded"] = alt_pseud.pseudonymize("ALT-PT-02", domain="patient") not in m_keys
        checks["same_day_hba1c_excluded"] = alt_pseud.pseudonymize("ALT-PT-03", domain="patient") not in m_keys
        checks["multi_obs_and_dup_counted_once"] = alt_pseud.pseudonymize("ALT-PT-04", domain="patient") in m_keys
        checks["missing_diagnosis_excluded"] = alt_pseud.pseudonymize("ALT-PT-13", domain="patient") not in m_keys
        checks["missing_medication_excluded"] = alt_pseud.pseudonymize("ALT-PT-14", domain="patient") not in m_keys

        # Confirm suppression boundaries 0, 1, 9 return identical generic payloads.
        r0 = execute_cohort_query(db_path, CohortQuerySpec(diagnosis_code="9990000"))
        r1 = execute_cohort_query(db_path, CohortQuerySpec(diagnosis_code="9990001"))
        r9 = execute_cohort_query(db_path, CohortQuerySpec(diagnosis_code="15777000"))
        checks["suppression_0_1_9_identical"] = (
            r0["status"] == r1["status"] == r9["status"] == "suppressed"
            and r0["count"] is None
            and r1["count"] is None
            and r9["count"] is None
            and r0["message"] == r1["message"] == r9["message"] == SUPPRESSED_MESSAGE
        )

        # Re-run pipeline with same synthetic key to confirm stable pseudonyms & identical totals.
        s2 = run_etl_pipeline(data_dir=raw_dir, db_path=db_path, reports_dir=None, key_path=key_path)
        c2 = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            keys2 = {str(r[0]) for r in c2.execute("SELECT patient_key FROM patients;").fetchall()}
        finally:
            c2.close()
        checks["stable_pseudonyms_across_runs"] = keys1 == keys2 and len(keys1) == 15
        checks["reproducible_totals_across_runs"] = s1["totals"] == s2["totals"]

    all_passed = all(checks.values())
    return {
        "status": "passed" if all_passed else "failed",
        "all_checks_passed": all_passed,
        "checks": checks,
        "passed_count": sum(1 for v in checks.values() if v),
        "total_checks": len(checks),
    }
