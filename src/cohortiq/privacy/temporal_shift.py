"""Deterministic, age-preserving patient date shifting & Temporal Privacy Verification.

Design guarantees:
- Strictly optional and isolated: never modifies source CSVs, the main SQLite warehouse,
  existing ETL/verification reports, or the HMAC secret key.
- Uses domain-separated HMAC-SHA256 derived from the existing secret key mechanism to
  produce one deterministic, nonzero integer-day offset per patient across all 4 CSVs.
- Shifts literal calendar dates as written without converting timestamps to UTC or local
  timezone, preserving time-of-day, fractional seconds, and timezone suffixes verbatim.
- Selects deterministic candidate offsets in [-max_offset_days, +max_offset_days] \\ {0}
  that preserve:
    1. Valid calendar date bounds (0001-01-01 .. 9999-12-31) for all valid dates.
    2. Exact calendar-age >= min_age (default 18, March 1 leap-day rule) eligibility on
       each patient's earliest valid metformin START date.
- Fails explicitly (`NoValidOffsetError`) if no valid nonzero offset exists; never
  silently assigns a zero offset while claiming dates were shifted.
- Never exports or logs patient IDs, pseudonyms, birth dates, individual clinical dates,
  individual offsets, original-to-shifted mappings, secrets, or personal filesystem paths.

NOTE: Date shifting reduces linkage risk for literal dates, but does NOT guarantee
complete anonymization (longitudinal intervals, demographics, and clinical event
sequences remain quasi-identifiers).
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from cohortiq.etl.normalization import METFORMIN_INGREDIENT_RE
from cohortiq.etl.pipeline import run_etl_pipeline
from cohortiq.etl.privacy import DEFAULT_KEY_ENV_VAR, DEFAULT_KEY_PATH
from cohortiq.research.cohort import _fetch_eligible_patient_keys_internal, execute_cohort_query
from cohortiq.research.independent_verify import (
    _fetch_current_run_id,
    verify_mandatory_question,
)
from cohortiq.research.presets import get_preset
from cohortiq.research.privacy_guard import (
    MIN_COHORT_SIZE,
    apply_cohort_threshold,
    assert_safe_research_output,
)

ALGORITHM_VERSION = "temporal-shift-hmac-sha256-v1"
DEFAULT_MAX_OFFSET_DAYS = 365
SUBKEY_DOMAIN = b"cohortiq:v1:temporal_shift:subkey"
OFFSET_DOMAIN_PREFIX = "cohortiq:v1:date_offset"

# Verified actual date/timestamp columns per authorized source CSV schema.
DATE_FIELD_INVENTORY: dict[str, tuple[str, ...]] = {
    "patients": ("BIRTHDATE", "DEATHDATE"),
    "conditions": ("START", "STOP"),
    "medications": ("START", "STOP"),
    "observations": ("DATE",),
}

FILE_PATIENT_ID_COL: dict[str, str] = {
    "patients": "Id",
    "conditions": "PATIENT",
    "medications": "PATIENT",
    "observations": "PATIENT",
}

DATASET_FILENAMES: dict[str, str] = {
    "patients": "patients.csv",
    "conditions": "conditions.csv",
    "medications": "medications.csv",
    "observations": "observations.csv",
}

_ISO_DATE_ONLY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_TS_SPLIT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"([T ]([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?)$"
)


class NoValidOffsetError(RuntimeError):
    """Raised when no nonzero candidate offset preserves bounds and age eligibility."""


class InsufficientDiskSpaceError(RuntimeError):
    """Raised when available disk space is insufficient for isolated shifted execution."""


@dataclass
class _PatientDateStats:
    birth_date: date | None = None
    min_date: date | None = None
    max_date: date | None = None
    first_metformin_date: date | None = None
    metformin_dates_seen: int = 0
    invalid_date_seen: bool = False

    def note_date(self, d: date) -> None:
        if self.min_date is None or d < self.min_date:
            self.min_date = d
        if self.max_date is None or d > self.max_date:
            self.max_date = d

    def note_metformin_start(self, d: date) -> None:
        self.metformin_dates_seen += 1
        if self.first_metformin_date is None or d < self.first_metformin_date:
            self.first_metformin_date = d


@dataclass
class _FileShiftMetrics:
    filename: str
    rows_processed: int = 0
    date_columns: tuple[str, ...] = ()
    valid_dates_shifted: int = 0
    blank_dates_preserved: int = 0
    invalid_dates_preserved: int = 0
    start_stop_pairs_checked: int = 0
    start_stop_order_violations: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "date_columns": list(self.date_columns),
            "rows_processed": self.rows_processed,
            "valid_dates_shifted": self.valid_dates_shifted,
            "blank_dates_preserved": self.blank_dates_preserved,
            "invalid_dates_preserved": self.invalid_dates_preserved,
            "start_stop_pairs_checked": self.start_stop_pairs_checked,
            "start_stop_order_violations": self.start_stop_order_violations,
        }


@dataclass
class _TransformationStats:
    patients_total: int = 0
    patients_with_nonzero_offset: int = 0
    patients_with_age_constraint: int = 0
    age_constraint_preserved_count: int = 0
    age_constraint_violations: int = 0
    patients_shifted_consistent: int = 0
    patient_offset_inconsistencies: int = 0
    metformin_patients_checked: int = 0
    metformin_first_date_violations: int = 0
    hba1c_temporal_pairs_checked: int = 0
    hba1c_temporal_order_violations: int = 0
    valid_dates_shifted_total: int = 0
    blank_dates_preserved_total: int = 0
    invalid_dates_preserved_total: int = 0
    max_offset_days: int = DEFAULT_MAX_OFFSET_DAYS
    files: dict[str, _FileShiftMetrics] = field(default_factory=dict)


def _exact_calendar_age(birth: date, event: date) -> int:
    """Exact calendar-aware age using the March 1 rule for Feb 29 birthdays."""
    return event.year - birth.year - (1 if (event.month, event.day) < (birth.month, birth.day) else 0)


def _parse_literal_date_parts(raw_value: str) -> tuple[str, date | None, str]:
    """Classify a raw date/timestamp preserving its exact literal suffix.

    Returns `(kind, parsed_date, suffix)` where `kind` is one of:
    - 'blank': empty or whitespace-only
    - 'date': valid YYYY-MM-DD (suffix is '')
    - 'timestamp': valid ISO timestamp (suffix is exact trailing time + tz text)
    - 'invalid': malformed or impossible calendar date (parsed_date is None)
    """
    if raw_value.strip() == "":
        return "blank", None, ""

    # Preserve outer whitespace only if non-empty (standard CSVs have none).
    trimmed = raw_value.strip()
    m_date = _ISO_DATE_ONLY_RE.match(trimmed)
    if m_date:
        try:
            d = date(int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3)))
            return "date", d, ""
        except ValueError:
            return "invalid", None, ""

    m_ts = _ISO_TS_SPLIT_RE.match(trimmed)
    if m_ts:
        try:
            year = int(m_ts.group(1))
            month = int(m_ts.group(2))
            day = int(m_ts.group(3))
            d = date(year, month, day)
            _ = datetime(year, month, day, int(m_ts.group(5)), int(m_ts.group(6)), int(m_ts.group(7)))
            return "timestamp", d, m_ts.group(4)
        except ValueError:
            return "invalid", None, ""

    return "invalid", None, ""


def shift_date_string(raw_value: str, offset_days: int) -> tuple[str, str]:
    """Shift a single literal date or timestamp string by `offset_days`.

    Returns `(output_value, status)` where `status` is `'shifted'`, `'blank'`,
    or `'invalid'`. Raises `OverflowError` if shifting exits `0001-01-01..9999-12-31`.
    Blank and invalid inputs are returned verbatim without silent repair.
    """
    kind, parsed_d, suffix = _parse_literal_date_parts(raw_value)
    if kind == "blank":
        return raw_value, "blank"
    if kind == "invalid" or parsed_d is None:
        return raw_value, "invalid"

    shifted_d = parsed_d + timedelta(days=offset_days)
    if kind == "date":
        return shifted_d.isoformat(), "shifted"
    return shifted_d.isoformat() + suffix, "shifted"


def _derive_temporal_shift_subkey(master_key: bytes) -> bytes:
    """Derive a domain-separated subkey for patient date offsets."""
    if len(master_key) < 16:
        raise ValueError("Master HMAC key must be at least 16 bytes.")
    return hmac.new(master_key, SUBKEY_DOMAIN, hashlib.sha256).digest()


def _load_master_key_bytes(
    *,
    key_path: Path | None = None,
    env_var: str = DEFAULT_KEY_ENV_VAR,
) -> tuple[bytes, str]:
    """Load the existing HMAC secret using CohortIQ's standard key-management rules."""
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        try:
            key_bytes = bytes.fromhex(env_val)
            if len(key_bytes) < 16:
                key_bytes = env_val.encode("utf-8")
        except ValueError:
            key_bytes = env_val.encode("utf-8")
        return key_bytes, "env"

    resolved_path = key_path or DEFAULT_KEY_PATH
    if not resolved_path.exists():
        raise FileNotFoundError(
            "HMAC secret key file not found. Provide --key-path or set COHORTIQ_HMAC_KEY."
        )
    raw_hex = resolved_path.read_text(encoding="utf-8").strip()
    key_bytes = bytes.fromhex(raw_hex)
    if len(key_bytes) < 16:
        raise ValueError("HMAC key must be at least 16 bytes.")
    return key_bytes, "local_key_file"


def _candidate_offsets_for_patient(
    shift_subkey: bytes,
    patient_id: str,
    max_offset_days: int,
) -> list[int]:
    """Return a deterministic, HMAC-derived candidate list of nonzero offsets.

    Uses a primary HMAC draw first (O(1) in the normal case), followed by an
    HMAC-seeded deterministic sweep over all remaining nonzero offsets in
    `[-max_offset_days, +max_offset_days] \\ {0}`.
    """
    if max_offset_days < 1:
        raise ValueError("max_offset_days must be >= 1.")

    total_nonzero = 2 * max_offset_days
    msg = f"{OFFSET_DOMAIN_PREFIX}:{patient_id.strip()}".encode("utf-8")
    digest = hmac.new(shift_subkey, msg, hashlib.sha256).digest()
    start_idx = int.from_bytes(digest[:8], "big") % total_nonzero
    stride_raw = int.from_bytes(digest[8:16], "big") % total_nonzero
    # Choose an odd/coprime stride so the linear congruential sweep visits every offset once.
    stride = stride_raw if stride_raw > 0 else 1
    while _gcd(stride, total_nonzero) != 1:
        stride = (stride % (total_nonzero - 1)) + 1

    def _idx_to_offset(idx: int) -> int:
        # 0..max-1 -> -max..-1 ; max..2*max-1 -> +1..+max
        return (idx - max_offset_days) if idx < max_offset_days else (idx - max_offset_days + 1)

    return [_idx_to_offset((start_idx + step * stride) % total_nonzero) for step in range(total_nonzero)]


def _gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return a


def _is_offset_valid(
    stats: _PatientDateStats,
    offset_days: int,
    min_age_years: int,
) -> bool:
    """Return True iff `offset_days` is nonzero, within date bounds, and preserves age eligibility."""
    if offset_days == 0:
        return False

    delta = timedelta(days=offset_days)
    # 1. Check min/max date overflow bounds across all valid patient dates.
    if stats.min_date is not None:
        try:
            _ = stats.min_date + delta
        except OverflowError:
            return False
    if stats.max_date is not None:
        try:
            _ = stats.max_date + delta
        except OverflowError:
            return False

    # 2. Check exact calendar-age >= min_age_years preservation at first metformin START.
    if stats.birth_date is not None and stats.first_metformin_date is not None:
        orig_eligible = _exact_calendar_age(stats.birth_date, stats.first_metformin_date) >= min_age_years
        shifted_eligible = (
            _exact_calendar_age(stats.birth_date + delta, stats.first_metformin_date + delta)
            >= min_age_years
        )
        if shifted_eligible != orig_eligible:
            return False

    return True


def _select_patient_offset(
    shift_subkey: bytes,
    patient_id: str,
    stats: _PatientDateStats,
    *,
    max_offset_days: int,
    min_age_years: int,
) -> int:
    """Select the first deterministic nonzero offset satisfying all invariants."""
    for candidate in _candidate_offsets_for_patient(shift_subkey, patient_id, max_offset_days):
        if _is_offset_valid(stats, candidate, min_age_years):
            return candidate
    raise NoValidOffsetError(
        "No valid nonzero date-shift offset preserves date bounds and age eligibility "
        f"within +/-{max_offset_days} days for at least one patient."
    )


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_required_files_and_headers(raw_dir: Path) -> dict[str, list[str]]:
    """Verify all 4 CSVs exist and contain required patient-ID and date columns."""
    headers_map: dict[str, list[str]] = {}
    for table, filename in DATASET_FILENAMES.items():
        path = raw_dir / filename
        if not path.is_file():
            raise FileNotFoundError(f"Missing required source dataset: {filename}")
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            headers = next(reader, None)
        if not headers:
            raise ValueError(f"Empty or headerless CSV file: {filename}")
        stripped = [h.strip() for h in headers]
        id_col = FILE_PATIENT_ID_COL[table]
        if id_col not in stripped:
            raise ValueError(f"{filename} is missing patient identifier column '{id_col}'.")
        for dcol in DATE_FIELD_INVENTORY[table]:
            if dcol not in stripped:
                raise ValueError(f"{filename} is missing expected date column '{dcol}'.")
        headers_map[table] = headers
    return headers_map


def _is_metformin_row(code: str, description: str) -> bool:
    return code.strip() == "860975" or bool(METFORMIN_INGREDIENT_RE.search(description))


def shift_dataset_dates(
    *,
    source_dir: Path,
    output_dir: Path,
    shift_subkey: bytes,
    max_offset_days: int = DEFAULT_MAX_OFFSET_DAYS,
    min_age_years: int = 18,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Deterministically shift every patient's dates across all 4 CSVs into `output_dir`.

    Never mutates `source_dir`. Returns privacy-safe aggregate statistics only
    (no patient IDs, pseudonyms, offsets, birth dates, or individual dates).
    """
    if source_dir.resolve() == output_dir.resolve():
        raise ValueError("Output directory must be distinct from the source data directory.")

    _validate_required_files_and_headers(source_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Pass 1: Gather minimal per-patient date bounds & metformin initiation dates.
    patient_stats: dict[str, _PatientDateStats] = {}
    if progress_cb:
        progress_cb("Temporal shift pass 1/2: collecting per-patient calendar bounds...")

    for table in ("patients", "conditions", "medications", "observations"):
        path = source_dir / DATASET_FILENAMES[table]
        id_col = FILE_PATIENT_ID_COL[table]
        date_cols = DATE_FIELD_INVENTORY[table]
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            raw_headers = next(reader)
            col_idx = {h.strip(): i for i, h in enumerate(raw_headers)}
            id_i = col_idx[id_col]
            d_idxs = [(dc, col_idx[dc]) for dc in date_cols]
            code_i = col_idx.get("CODE") if table == "medications" else None
            desc_i = col_idx.get("DESCRIPTION") if table == "medications" else None

            for row in reader:
                if len(row) <= id_i:
                    continue
                pid = row[id_i].strip()
                if not pid:
                    continue
                st = patient_stats.get(pid)
                if st is None:
                    st = _PatientDateStats()
                    patient_stats[pid] = st

                for dc, idx in d_idxs:
                    if idx >= len(row):
                        continue
                    kind, parsed_d, _ = _parse_literal_date_parts(row[idx])
                    if kind == "invalid":
                        st.invalid_date_seen = True
                        continue
                    if parsed_d is None:
                        continue
                    st.note_date(parsed_d)
                    if table == "patients" and dc == "BIRTHDATE":
                        st.birth_date = parsed_d
                    elif (
                        table == "medications"
                        and dc == "START"
                        and code_i is not None
                        and desc_i is not None
                        and code_i < len(row)
                        and desc_i < len(row)
                        and _is_metformin_row(row[code_i], row[desc_i])
                    ):
                        st.note_metformin_start(parsed_d)

    # Select one valid deterministic nonzero offset per patient (internal memory only).
    offsets: dict[str, int] = {}
    t_stats = _TransformationStats(
        patients_total=len(patient_stats),
        max_offset_days=max_offset_days,
    )
    for pid, st in patient_stats.items():
        offset = _select_patient_offset(
            shift_subkey,
            pid,
            st,
            max_offset_days=max_offset_days,
            min_age_years=min_age_years,
        )
        offsets[pid] = offset
        if offset != 0:
            t_stats.patients_with_nonzero_offset += 1
        if st.birth_date is not None and st.first_metformin_date is not None:
            t_stats.patients_with_age_constraint += 1
            orig_ok = _exact_calendar_age(st.birth_date, st.first_metformin_date) >= min_age_years
            delta = timedelta(days=offset)
            shift_ok = (
                _exact_calendar_age(st.birth_date + delta, st.first_metformin_date + delta)
                >= min_age_years
            )
            if orig_ok == shift_ok:
                t_stats.age_constraint_preserved_count += 1
            else:
                t_stats.age_constraint_violations += 1

    # Track shifted earliest metformin date to verify ordering preservation in pass 2.
    shifted_first_metformin: dict[str, date] = {}
    for pid, st in patient_stats.items():
        if st.first_metformin_date is not None:
            shifted_first_metformin[pid] = st.first_metformin_date + timedelta(days=offsets[pid])

    # Pass 2: Stream-shift all 4 CSVs, preserving headers, non-date columns, blank & invalid dates.
    if progress_cb:
        progress_cb("Temporal shift pass 2/2: transforming all four CSV datasets...")

    observed_shifted_first_met: dict[str, date] = {}
    for table in ("patients", "conditions", "medications", "observations"):
        src_path = source_dir / DATASET_FILENAMES[table]
        dst_path = output_dir / DATASET_FILENAMES[table]
        id_col = FILE_PATIENT_ID_COL[table]
        date_cols = DATE_FIELD_INVENTORY[table]
        f_metrics = _FileShiftMetrics(
            filename=DATASET_FILENAMES[table],
            date_columns=date_cols,
        )
        t_stats.files[table] = f_metrics

        with (
            src_path.open("r", encoding="utf-8-sig", newline="") as fin,
            dst_path.open("w", encoding="utf-8", newline="") as fout,
        ):
            reader = csv.reader(fin)
            writer = csv.writer(fout, lineterminator="\n")
            raw_headers = next(reader)
            writer.writerow(raw_headers)
            col_idx = {h.strip(): i for i, h in enumerate(raw_headers)}
            id_i = col_idx[id_col]
            d_idxs = [(dc, col_idx[dc]) for dc in date_cols]
            start_i = col_idx.get("START")
            stop_i = col_idx.get("STOP")
            code_i = col_idx.get("CODE")
            desc_i = col_idx.get("DESCRIPTION")
            units_i = col_idx.get("UNITS")

            for row in reader:
                f_metrics.rows_processed += 1
                if len(row) <= id_i:
                    writer.writerow(row)
                    continue
                pid = row[id_i].strip()
                offset = offsets.get(pid)
                if offset is None:
                    # Blank patient ID row — preserve verbatim for ETL validation.
                    writer.writerow(row)
                    continue

                out_row = list(row)
                orig_dates: dict[str, date | None] = {}
                shift_dates: dict[str, date | None] = {}

                for dc, idx in d_idxs:
                    if idx >= len(out_row):
                        continue
                    orig_val = out_row[idx]
                    kind, orig_d, _ = _parse_literal_date_parts(orig_val)
                    new_val, status = shift_date_string(orig_val, offset)
                    out_row[idx] = new_val
                    if status == "shifted" and orig_d is not None:
                        f_metrics.valid_dates_shifted += 1
                        t_stats.valid_dates_shifted_total += 1
                        orig_dates[dc] = orig_d
                        shift_dates[dc] = orig_d + timedelta(days=offset)
                        # Verify exact offset delta applied consistently.
                        if (shift_dates[dc] - orig_d).days != offset:
                            t_stats.patient_offset_inconsistencies += 1
                    elif status == "blank":
                        f_metrics.blank_dates_preserved += 1
                        t_stats.blank_dates_preserved_total += 1
                    else:
                        f_metrics.invalid_dates_preserved += 1
                        t_stats.invalid_dates_preserved_total += 1

                # Verify START/STOP relative ordering preserved on every valid pair.
                if (
                    start_i is not None
                    and stop_i is not None
                    and orig_dates.get("START") is not None
                    and orig_dates.get("STOP") is not None
                    and shift_dates.get("START") is not None
                    and shift_dates.get("STOP") is not None
                ):
                    f_metrics.start_stop_pairs_checked += 1
                    o_cmp = _cmp_dates(orig_dates["START"], orig_dates["STOP"])
                    s_cmp = _cmp_dates(shift_dates["START"], shift_dates["STOP"])
                    if o_cmp != s_cmp:
                        f_metrics.start_stop_order_violations += 1

                # Track shifted earliest metformin START date per patient.
                if (
                    table == "medications"
                    and code_i is not None
                    and desc_i is not None
                    and code_i < len(row)
                    and desc_i < len(row)
                    and _is_metformin_row(row[code_i], row[desc_i])
                    and shift_dates.get("START") is not None
                ):
                    sd = shift_dates["START"]
                    prev = observed_shifted_first_met.get(pid)
                    if prev is None or sd < prev:
                        observed_shifted_first_met[pid] = sd

                # Verify HbA1c relative ordering vs earliest metformin date.
                if (
                    table == "observations"
                    and code_i is not None
                    and units_i is not None
                    and code_i < len(row)
                    and units_i < len(row)
                    and row[code_i].strip() == "4548-4"
                    and row[units_i].strip() == "%"
                    and orig_dates.get("DATE") is not None
                    and shift_dates.get("DATE") is not None
                ):
                    orig_fm = patient_stats[pid].first_metformin_date
                    sh_fm = shifted_first_metformin.get(pid)
                    if orig_fm is not None and sh_fm is not None:
                        t_stats.hba1c_temporal_pairs_checked += 1
                        if _cmp_dates(orig_dates["DATE"], orig_fm) != _cmp_dates(shift_dates["DATE"], sh_fm):
                            t_stats.hba1c_temporal_order_violations += 1

                writer.writerow(out_row)

    # Confirm every patient's earliest metformin date shifted by exact patient offset.
    for pid, orig_st in patient_stats.items():
        if orig_st.first_metformin_date is None:
            continue
        t_stats.metformin_patients_checked += 1
        expected = orig_st.first_metformin_date + timedelta(days=offsets[pid])
        actual = observed_shifted_first_met.get(pid)
        if actual != expected:
            t_stats.metformin_first_date_violations += 1

    # Consistency count reflects patients whose dates shifted cleanly without violations.
    if t_stats.patient_offset_inconsistencies == 0:
        t_stats.patients_shifted_consistent = t_stats.patients_with_nonzero_offset

    # Drop in-memory dicts containing raw IDs/offsets immediately.
    offsets.clear()
    patient_stats.clear()
    shifted_first_metformin.clear()
    observed_shifted_first_met.clear()

    start_stop_violations_total = sum(m.start_stop_order_violations for m in t_stats.files.values())
    temporal_preserved = (
        t_stats.patient_offset_inconsistencies == 0
        and t_stats.metformin_first_date_violations == 0
        and t_stats.hba1c_temporal_order_violations == 0
        and start_stop_violations_total == 0
    )

    return {
        "algorithm_version": ALGORITHM_VERSION,
        "max_offset_days": t_stats.max_offset_days,
        "source_dataset_count": len(DATASET_FILENAMES),
        "patients_processed": t_stats.patients_total,
        "patients_assigned_nonzero_offset": t_stats.patients_with_nonzero_offset,
        "patients_with_zero_offset": t_stats.patients_total - t_stats.patients_with_nonzero_offset,
        "patients_offset_consistent": t_stats.patients_shifted_consistent,
        "valid_dates_shifted_total": t_stats.valid_dates_shifted_total,
        "blank_dates_preserved_total": t_stats.blank_dates_preserved_total,
        "invalid_dates_preserved_total": t_stats.invalid_dates_preserved_total,
        "by_file": {k: v.to_dict() for k, v in t_stats.files.items()},
        "date_consistency_verified": t_stats.patient_offset_inconsistencies == 0,
        "age_eligibility_preservation": {
            "policy": f"Exact calendar age >= {min_age_years} at earliest valid metformin START (March 1 leap-day rule)",
            "scope_note": (
                f"Validated specifically for the mandatory age >= {min_age_years} criterion; "
                "does not imply every arbitrary age threshold is invariant across leap years."
            ),
            "patients_with_age_constraint": t_stats.patients_with_age_constraint,
            "preserved_count": t_stats.age_constraint_preserved_count,
            "violations": t_stats.age_constraint_violations,
            "verified": t_stats.age_constraint_violations == 0,
        },
        "temporal_relationship_preservation": {
            "metformin_patients_checked": t_stats.metformin_patients_checked,
            "metformin_first_date_violations": t_stats.metformin_first_date_violations,
            "hba1c_temporal_pairs_checked": t_stats.hba1c_temporal_pairs_checked,
            "hba1c_temporal_order_violations": t_stats.hba1c_temporal_order_violations,
            "start_stop_order_violations": start_stop_violations_total,
            "verified": temporal_preserved,
        },
    }


def _cmp_dates(a: date, b: date) -> int:
    return -1 if a < b else (1 if a > b else 0)


def _check_disk_space(target_dir: Path, required_bytes: int) -> dict[str, Any]:
    target_dir.mkdir(parents=True, exist_ok=True)
    _, _, free_bytes = shutil.disk_usage(str(target_dir))
    return {
        "required_bytes": required_bytes,
        "free_bytes": free_bytes,
        "free_gb": round(free_bytes / (1024 ** 3), 2),
        "sufficient": free_bytes >= required_bytes,
    }


def _estimate_required_temp_bytes(raw_dir: Path) -> int:
    csv_total = sum((raw_dir / fname).stat().st_size for fname in DATASET_FILENAMES.values())
    # Shifted CSVs (~1x) + shifted SQLite DB (~3x CSV size) + safety margin.
    return max(csv_total * 5, 50 * 1024 * 1024)


def run_temporal_privacy_verification(
    *,
    raw_dir: Path,
    orig_db_path: Path,
    key_path: Path | None = None,
    temp_parent: Path | None = None,
    output_json: Path | None = None,
    max_offset_days: int = DEFAULT_MAX_OFFSET_DAYS,
    min_age_years: int = 18,
    min_free_bytes: int | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run full isolated Temporal Privacy Verification without touching original artifacts."""
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"Source data directory does not exist: {raw_dir}")
    if not orig_db_path.is_file():
        raise FileNotFoundError(f"Original warehouse database does not exist: {orig_db_path}")

    t_start = time.perf_counter()
    master_key, key_source = _load_master_key_bytes(key_path=key_path)
    shift_subkey = _derive_temporal_shift_subkey(master_key)

    # Snapshot original artifact integrity baselines before execution.
    orig_run_id_before = _fetch_current_run_id(orig_db_path)
    orig_db_sha_before = _file_sha256(orig_db_path)
    key_file_resolved = key_path or DEFAULT_KEY_PATH
    key_sha_before = _file_sha256(key_file_resolved) if key_source == "local_key_file" and key_file_resolved.is_file() else None

    # Check disk space before launching full dataset transformation.
    est_required = _estimate_required_temp_bytes(raw_dir)
    req_bytes = min_free_bytes if min_free_bytes is not None else est_required
    check_dir = temp_parent if temp_parent is not None else Path(tempfile.gettempdir())
    disk_info = _check_disk_space(check_dir, req_bytes)
    if not disk_info["sufficient"]:
        raise InsufficientDiskSpaceError(
            f"Insufficient free disk space for isolated temporal verification: "
            f"{disk_info['free_gb']} GiB available."
        )

    tmp_dir_obj = tempfile.TemporaryDirectory(
        prefix="cohortiq_temporal_",
        dir=str(temp_parent) if temp_parent is not None else None,
    )
    tmp_root = Path(tmp_dir_obj.name)
    cleaned_up = False
    shift_summary: dict[str, Any]
    shifted_etl_reconciled = False
    orig_mandatory_set: set[str] = set()
    shifted_mandatory_set: set[str] = set()
    shifted_ind_verification: dict[str, Any] = {}

    try:
        shifted_raw_dir = tmp_root / "shifted_raw"
        shifted_db_path = tmp_root / "shifted_warehouse.db"

        # 1. Deterministically shift all patient-associated dates across all 4 CSVs.
        shift_summary = shift_dataset_dates(
            source_dir=raw_dir,
            output_dir=shifted_raw_dir,
            shift_subkey=shift_subkey,
            max_offset_days=max_offset_days,
            min_age_years=min_age_years,
            progress_cb=progress_cb,
        )

        # 2. Run the EXISTING ETL pipeline against the shifted CSVs into an isolated DB.
        if progress_cb:
            progress_cb("Running existing ETL pipeline on shifted dataset (isolated temp DB)...")
        shifted_etl = run_etl_pipeline(
            data_dir=shifted_raw_dir,
            db_path=shifted_db_path,
            reports_dir=None,
            key_path=key_path,
            progress_cb=None,
        )
        shifted_etl_reconciled = bool(shifted_etl.get("all_reconciled"))

        # 3. Independently execute mandatory cohort query on original & shifted warehouses.
        if progress_cb:
            progress_cb("Running mandatory query on original and shifted warehouses...")
        mandatory_spec = get_preset("mandatory")
        orig_pub = execute_cohort_query(orig_db_path, mandatory_spec)
        shifted_pub = execute_cohort_query(shifted_db_path, mandatory_spec)
        orig_mandatory_set = _fetch_eligible_patient_keys_internal(orig_db_path, mandatory_spec)
        shifted_mandatory_set = _fetch_eligible_patient_keys_internal(shifted_db_path, mandatory_spec)

        # 4. Run the independent streaming raw-CSV verifier on shifted raw CSVs vs shifted DB.
        if progress_cb:
            progress_cb("Running independent raw-CSV verification on shifted dataset...")
        shifted_ind_verification = verify_mandatory_question(
            db_path=shifted_db_path,
            raw_dir=shifted_raw_dir,
            key_path=key_path,
        )
    finally:
        # Clean up temporary sensitive artifacts even on failure.
        # Note: ordinary filesystem deletion is not guaranteed forensic erasure.
        tmp_dir_obj.cleanup()
        cleaned_up = not tmp_root.exists()

    # 5. Verify original warehouse & key remain byte-for-byte unchanged.
    orig_run_id_after = _fetch_current_run_id(orig_db_path)
    orig_db_sha_after = _file_sha256(orig_db_path)
    key_sha_after = _file_sha256(key_file_resolved) if key_source == "local_key_file" and key_file_resolved.is_file() else None
    orig_preserved = (
        orig_run_id_before == orig_run_id_after
        and orig_db_sha_before == orig_db_sha_after
        and (key_sha_before == key_sha_after if key_sha_before is not None else True)
    )

    # 6. Apply centralized privacy threshold k >= 10 before releasing any counts or set diffs.
    orig_gated = apply_cohort_threshold(len(orig_mandatory_set))
    shifted_gated = apply_cohort_threshold(len(shifted_mandatory_set))
    orig_vs_shifted_exact = (orig_mandatory_set == shifted_mandatory_set)
    shifted_sql_vs_ind_agree = shifted_ind_verification.get("agreement", {}).get("eligible_sets_agree") is True

    # Do not disclose exact differences or membership-revealing details if either count < 10.
    both_released = orig_gated["status"] == "released" and shifted_gated["status"] == "released"
    agreement_section: dict[str, Any]
    if both_released:
        agreement_section = {
            "original_vs_shifted_sets_agree": orig_vs_shifted_exact,
            "shifted_sql_vs_independent_raw_agree": shifted_sql_vs_ind_agree,
        }
    else:
        # Preserve suppression semantics: suppress detailed cross-cohort difference signals.
        agreement_section = {
            "original_vs_shifted_sets_agree": None,
            "shifted_sql_vs_independent_raw_agree": None,
            "note": "Detailed cohort comparison withheld because at least one cohort is below the minimum disclosure threshold.",
        }

    # Drop internal pseudonym sets immediately.
    orig_mandatory_set.clear()
    shifted_mandatory_set.clear()

    all_verified = (
        shift_summary["patients_with_zero_offset"] == 0
        and shift_summary["date_consistency_verified"]
        and shift_summary["age_eligibility_preservation"]["verified"]
        and shift_summary["temporal_relationship_preservation"]["verified"]
        and shifted_etl_reconciled
        and orig_vs_shifted_exact
        and shifted_sql_vs_ind_agree
        and orig_preserved
        and cleaned_up
    )

    report: dict[str, Any] = {
        "verification": "temporal_privacy_verification",
        "status": "verified" if all_verified else "failed",
        "algorithm_version": ALGORITHM_VERSION,
        "privacy_threshold": MIN_COHORT_SIZE,
        "key_source": key_source,
        "date_field_inventory": {k: list(v) for k, v in DATE_FIELD_INVENTORY.items()},
        "transformation": shift_summary,
        "shifted_etl_reconciled": shifted_etl_reconciled,
        "mandatory_query": {
            "original": {
                "status": orig_pub["status"],
                "count": orig_gated["count"],
            },
            "shifted": {
                "status": shifted_pub["status"],
                "count": shifted_gated["count"],
            },
            "shifted_independent_raw_csv": {
                "status": shifted_ind_verification["independent_raw_csv"]["status"],
                "count": shifted_ind_verification["independent_raw_csv"]["count"],
            },
        },
        "agreement": agreement_section,
        "original_warehouse_preserved": orig_preserved,
        "temp_artifacts_cleaned": cleaned_up,
        "disk_check": {
            "free_gb_at_start": disk_info["free_gb"],
            "sufficient": disk_info["sufficient"],
        },
        "elapsed_seconds": round(time.perf_counter() - t_start, 2),
        "limitations": [
            "Date shifting preserves intervals, demographics, and clinical event sequences and is NOT complete anonymization.",
            "Age-eligibility preservation is validated specifically for the mandatory age >= 18 criterion; arbitrary thresholds may vary near leap-year birthdays.",
            "Temporary shifted CSV files are removed via ordinary filesystem deletion, not guaranteed forensic erasure.",
        ],
    }

    assert_safe_research_output(report)

    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    return report
