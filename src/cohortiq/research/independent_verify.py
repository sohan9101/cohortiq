"""Independent raw-CSV verifier for the mandatory CohortIQ research question.

Design isolation:
- Does NOT import `query_builder.py`, `cohort.py`, `normalization.py`, or `validation.py`.
- Streams all four raw CSV files directly using Python stdlib `csv`, `datetime`, and sets/dicts.
- Applies organizer rules independently:
    * T2D diagnosis: SNOMED code '44054006' on any date.
    * Metformin: RxNorm code '860975' OR case-insensitive word-boundary 'metformin'.
    * First metformin date: earliest valid literal START calendar date across all metformin rows.
    * Age >= 18 on first metformin date (exact calendar-aware comparison; March 1 leap-day rule).
    * HbA1c: LOINC '4548-4', unit '%', numeric value strictly > 5.7, literal calendar date
      strictly > first metformin calendar date.
    * Distinct patient counts (immune to duplicate observations).
- Never prints, logs, or exports any raw or pseudonymous patient identifier.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import os
import re
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from cohortiq.research.privacy_guard import (
    MIN_COHORT_SIZE,
    apply_cohort_threshold,
    assert_safe_research_output,
)

_METFORMIN_RE = re.compile(r"\bmetformin\b", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_DT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ]([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(\.\d+)?"
    r"(Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?$"
)


def _independent_calendar_date(raw: str) -> date | None:
    s = raw.strip()
    m = _ISO_DATE_RE.match(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m2 = _ISO_DT_RE.match(s)
    if m2:
        try:
            d = date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
            _ = datetime(d.year, d.month, d.day, int(m2.group(4)), int(m2.group(5)), int(m2.group(6)))
            return d
        except ValueError:
            return None
    return None


def _independent_exact_age(birth: date, event: date) -> int:
    # March 1 rule for Feb 29 birthdays: (2, 28) < (2, 29) -> subtract 1; (3, 1) >= (2, 29) -> do not.
    return event.year - birth.year - (1 if (event.month, event.day) < (birth.month, birth.day) else 0)


def _load_hmac_key(key_path: Path | None) -> bytes:
    env_val = os.environ.get("COHORTIQ_HMAC_KEY", "").strip()
    if env_val:
        try:
            raw = bytes.fromhex(env_val)
            return raw if len(raw) >= 16 else env_val.encode("utf-8")
        except ValueError:
            return env_val.encode("utf-8")
    target = key_path or (Path(__file__).resolve().parents[3] / "data" / "secrets" / "cohortiq_hmac.key")
    return bytes.fromhex(target.read_text(encoding="utf-8").strip())


def _pseudo_patient(key_bytes: bytes, raw_id: str) -> str:
    msg = f"cohortiq:v1:patient:{raw_id.strip()}".encode("utf-8")
    return "pt_" + hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def compute_mandatory_raw_patient_set(raw_dir: Path) -> set[str]:
    """Independently compute eligible raw patient IDs (internal only; never export)."""
    birth_dates: dict[str, date] = {}
    with (raw_dir / "patients.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            pid = row["Id"].strip()
            bd = _independent_calendar_date(row["BIRTHDATE"])
            if pid and bd is not None:
                birth_dates[pid] = bd

    t2d_patients: set[str] = set()
    with (raw_dir / "conditions.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            pid = row["PATIENT"].strip()
            if pid in birth_dates and row["CODE"].strip() == "44054006":
                t2d_patients.add(pid)

    first_metformin: dict[str, date] = {}
    with (raw_dir / "medications.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            pid = row["PATIENT"].strip()
            if pid not in birth_dates:
                continue
            code = row["CODE"].strip()
            desc = row["DESCRIPTION"].strip()
            if code == "860975" or _METFORMIN_RE.search(desc):
                start_d = _independent_calendar_date(row["START"])
                if start_d is None:
                    continue
                prev = first_metformin.get(pid)
                if prev is None or start_d < prev:
                    first_metformin[pid] = start_d

    # Filter to T2D patients whose exact age on earliest metformin date is >= 18.
    adult_t2d_metformin: dict[str, date] = {}
    for pid in t2d_patients:
        fm = first_metformin.get(pid)
        if fm is None:
            continue
        if _independent_exact_age(birth_dates[pid], fm) >= 18:
            adult_t2d_metformin[pid] = fm

    eligible: set[str] = set()
    with (raw_dir / "observations.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            pid = row["PATIENT"].strip()
            fm = adult_t2d_metformin.get(pid)
            if fm is None or pid in eligible:
                continue
            if row["CODE"].strip() != "4548-4":
                continue
            if row["UNITS"].strip() != "%":
                continue
            if row["TYPE"].strip().lower() != "numeric":
                continue
            obs_d = _independent_calendar_date(row["DATE"])
            if obs_d is None or obs_d <= fm:
                continue
            try:
                val = float(row["VALUE"].strip())
            except ValueError:
                continue
            if val != val or val in (float("inf"), float("-inf")):
                continue
            if val > 5.7:
                eligible.add(pid)

    return eligible


def _fetch_primary_mandatory_set_sql(db_path: Path) -> set[str]:
    """Read the primary SQL warehouse result directly for independent cross-check."""
    sql = """
    WITH diag_patients AS (
        SELECT DISTINCT patient_key FROM conditions WHERE code = ?
    ),
    first_med AS (
        SELECT patient_key, MIN(start_date) AS first_med_date
        FROM medications
        WHERE is_metformin = 1
        GROUP BY patient_key
    ),
    adult_t2d_med AS (
        SELECT fm.patient_key, fm.first_med_date
        FROM first_med fm
        INNER JOIN diag_patients dp ON dp.patient_key = fm.patient_key
        INNER JOIN patients p ON p.patient_key = fm.patient_key
        WHERE (
            CAST(SUBSTR(fm.first_med_date, 1, 4) AS INTEGER)
            - CAST(SUBSTR(p.birth_date, 1, 4) AS INTEGER)
            - CASE WHEN SUBSTR(fm.first_med_date, 6, 5) < SUBSTR(p.birth_date, 6, 5) THEN 1 ELSE 0 END
        ) >= ?
    )
    SELECT DISTINCT a.patient_key
    FROM adult_t2d_med a
    WHERE EXISTS (
        SELECT 1
        FROM observations o
        WHERE o.patient_key = a.patient_key
          AND o.code = ?
          AND o.observation_type = 'numeric'
          AND o.unit_standardized = ?
          AND o.value_numeric IS NOT NULL
          AND o.value_numeric > ?
          AND o.observation_date > a.first_med_date
    );
    """
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        return {
            str(r[0])
            for r in conn.execute(sql, ("44054006", 18, "4548-4", "%", 5.7)).fetchall()
        }
    finally:
        conn.close()


def _fetch_current_run_id(db_path: Path) -> str | None:
    """Read the latest completed warehouse run_id for verification linkage."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute(
            """
            SELECT run_id
            FROM pipeline_runs
            WHERE status = 'completed'
            ORDER BY started_at_utc DESC
            LIMIT 1;
            """
        ).fetchone()
        return str(row[0]) if row and row[0] is not None else None
    finally:
        conn.close()


def verify_mandatory_question(
    *,
    db_path: Path,
    raw_dir: Path,
    key_path: Path | None = None,
) -> dict[str, Any]:
    """Compare primary SQL warehouse set vs independent streaming raw-CSV set privately."""
    warehouse_run_id = _fetch_current_run_id(db_path)

    t_primary = time.perf_counter()
    primary_set = _fetch_primary_mandatory_set_sql(db_path)
    primary_ms = (time.perf_counter() - t_primary) * 1000.0

    t_ind = time.perf_counter()
    ind_raw_set = compute_mandatory_raw_patient_set(raw_dir)
    key_bytes = _load_hmac_key(key_path)
    ind_pseudo_set = {_pseudo_patient(key_bytes, pid) for pid in ind_raw_set}
    ind_ms = (time.perf_counter() - t_ind) * 1000.0

    only_primary = len(primary_set - ind_pseudo_set)
    only_independent = len(ind_pseudo_set - primary_set)
    exact_match = only_primary == 0 and only_independent == 0

    primary_gated = apply_cohort_threshold(len(primary_set))
    ind_gated = apply_cohort_threshold(len(ind_pseudo_set))

    # Avoid leaking small suppressed set differences if either cohort is suppressed.
    diff_info: dict[str, Any] = {"eligible_sets_agree": exact_match}
    if primary_gated["status"] == "released" and ind_gated["status"] == "released":
        diff_info["only_in_primary_count"] = only_primary
        diff_info["only_in_independent_count"] = only_independent
    else:
        diff_info["only_in_primary_count"] = None
        diff_info["only_in_independent_count"] = None

    payload: dict[str, Any] = {
        "verification": "mandatory_research_question",
        "warehouse_run_id": warehouse_run_id,
        "privacy_threshold": MIN_COHORT_SIZE,
        "primary_sql": {**primary_gated, "elapsed_ms": round(primary_ms, 2)},
        "independent_raw_csv": {**ind_gated, "elapsed_ms": round(ind_ms, 2)},
        "agreement": diff_info,
    }
    assert_safe_research_output(payload)
    return payload
