"""Streaming Python standard-library + SQLite profiling engine for CohortIQ.

Privacy guarantees:
- Streams CSV rows one at a time without loading whole tables into memory.
- Uses 128-bit BLAKE2b digests for high-cardinality distinct counts and SQLite on-disk
  temp indexing for exact duplicate detection across 1M+ rows.
- Never stores, prints, or exports raw patient records, IDs, names, addresses, or
  individual dates.
"""

from __future__ import annotations

import csv
import hashlib
import re
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from cohortiq.config import (
    DATASET_SPECS,
    HBA1C_LOINC_CODE,
    SENSITIVE_COLUMN_NAMES,
    TYPE2_DIABETES_SNOMED_CODE,
)

SENTINEL_NULLS: frozenset[str] = frozenset(
    {"null", "none", "na", "n/a", "nan", "unknown", "missing", "-"}
)
DATE_COL_HINT_RE = re.compile(r"(DATE|START|STOP|TIME)", re.IGNORECASE)
UUID_FULL_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
ISO_DATE_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
ISO_DT_Z_RE = re.compile(
    r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])[T ]"
    r"([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?Z$"
)
ISO_DT_OFF_RE = re.compile(
    r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])[T ]"
    r"([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?[+-]([01]\d|2[0-3]):?[0-5]\d$"
)
ISO_DT_NAIVE_RE = re.compile(
    r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])[T ]"
    r"([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?$"
)
INT_RE = re.compile(r"^[+-]?\d+$")
FLOAT_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
BOOL_STRS: frozenset[str] = frozenset({"true", "false"})
MIDNIGHT_Z_RE = re.compile(r"[T ]00:00:00(\.0+)?Z$")
METFORMIN_BRAND_RE = re.compile(
    r"(glucophage|fortamet|glumetza|riomet|janumet|kombiglyze|xigduo|invokamet|"
    r"synjardy|avandamet|actoplus|prandimet|kazano|jentadueto|glyxambi|segluromet|"
    r"metaglip|glucovance)"
)
DIABETES_RE = re.compile(r"(diabet|prediab|hyperglyc)")
HBA1C_RE = re.compile(r"(a1c|hba1c|glycohemoglobin|glycated hemoglobin)")
DIGITS_RE = re.compile(r"[0-9]")
LETTERS_RE = re.compile(r"[A-Za-z]")
DIGITS_ONLY_RE = re.compile(r"^[0-9]+$")


def _hash16(value: str) -> bytes:
    """Return a 128-bit BLAKE2b digest so raw identifiers are never retained in memory."""
    return hashlib.blake2b(value.encode("utf-8", errors="replace"), digest_size=16).digest()


def _hash_row(row: list[str]) -> bytes:
    """Hash a CSV row unambiguously using length-prefixed field encoding."""
    h = hashlib.blake2b(digest_size=16)
    for field in row:
        raw = field.encode("utf-8", errors="replace")
        h.update(len(raw).to_bytes(4, "little"))
        h.update(raw)
    return h.digest()


def _mask_format(value: str) -> str:
    """Mask digits as 9 and ASCII letters as A to expose structural format without raw values."""
    return LETTERS_RE.sub("A", DIGITS_RE.sub("9", value))


def _parse_temporal(val: str) -> tuple[str, date | None, datetime | None, bool]:
    """Classify and validate a trimmed date/timestamp string.

    Returns (format_class, parsed_calendar_date, parsed_utc_or_naive_dt, is_non_midnight_z).
    """
    if ISO_DATE_RE.match(val):
        try:
            d = date(int(val[0:4]), int(val[5:7]), int(val[8:10]))
            return "iso_date", d, datetime(d.year, d.month, d.day), False
        except ValueError:
            return "iso_date", None, None, False

    if ISO_DT_Z_RE.match(val):
        try:
            dt = datetime.fromisoformat(val[:-1] + "+00:00")
            is_non_mid = MIDNIGHT_Z_RE.search(val) is None
            return "iso_datetime_utc_z", dt.date(), dt, is_non_mid
        except ValueError:
            return "iso_datetime_utc_z", None, None, False

    if ISO_DT_OFF_RE.match(val):
        try:
            norm = val
            if re.search(r"[+-]\d{4}$", val):
                norm = val[:-2] + ":" + val[-2:]
            dt = datetime.fromisoformat(norm).astimezone(timezone.utc)
            return "iso_datetime_offset", date(int(val[0:4]), int(val[5:7]), int(val[8:10])), dt, False
        except ValueError:
            return "iso_datetime_offset", None, None, False

    if ISO_DT_NAIVE_RE.match(val):
        try:
            dt = datetime.fromisoformat(val)
            return "iso_datetime_naive", dt.date(), dt, False
        except ValueError:
            return "iso_datetime_naive", None, None, False

    # Fallback check for alternate valid ISO forms or common formats.
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt_cmp = dt.astimezone(timezone.utc)
        else:
            dt_cmp = dt
        return "other", dt.date(), dt_cmp, False
    except ValueError:
        return "other", None, None, False


def _infer_sql_type(flags: dict[str, int], non_missing: int) -> str:
    """Infer an exact SQL-compatible column type from full-scan type flags."""
    if non_missing == 0:
        return "VARCHAR"
    if flags["bool"] == non_missing:
        return "BOOLEAN"
    if flags["int"] == non_missing:
        return "BIGINT"
    if flags["float"] == non_missing:
        return "DOUBLE"
    if flags["date"] == non_missing:
        return "DATE"
    if flags["ts_tz"] > 0 and (flags["date"] + flags["ts_naive"] + flags["ts_tz"]) == non_missing:
        return "TIMESTAMPTZ"
    if flags["ts_naive"] > 0 and (flags["date"] + flags["ts_naive"]) == non_missing:
        return "TIMESTAMP"
    return "VARCHAR"


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    """Compute linear-interpolated quantile across sorted numeric values."""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return round(sorted_vals[0], 4)
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return round(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]), 4)


def _find_col_index(columns: list[str], target: str) -> int | None:
    target_upper = target.upper()
    for idx, col in enumerate(columns):
        if col.upper() == target_upper:
            return idx
    return None


def _new_date_acc() -> dict[str, Any]:
    return {
        "non_missing_count": 0,
        "iso_date_count": 0,
        "iso_datetime_utc_z_count": 0,
        "iso_datetime_offset_count": 0,
        "iso_datetime_naive_count": 0,
        "other_format_count": 0,
        "invalid_date_count": 0,
        "non_midnight_utc_z_count": 0,
        "future_date_count": 0,
        "min_year": None,
        "max_year": None,
        "masks": Counter(),
    }


def _update_date_acc(
    acc: dict[str, Any],
    trimmed: str,
    today: date,
) -> tuple[date | None, datetime | None]:
    acc["non_missing_count"] += 1
    fmt_cls, d, dt, non_mid = _parse_temporal(trimmed)
    count_key = "other_format_count" if fmt_cls == "other" else f"{fmt_cls}_count"
    acc[count_key] += 1
    if non_mid:
        acc["non_midnight_utc_z_count"] += 1
    if len(acc["masks"]) < 100 or _mask_format(trimmed) in acc["masks"]:
        acc["masks"][_mask_format(trimmed)] += 1
    if d is None and dt is None:
        acc["invalid_date_count"] += 1
    else:
        yr = d.year if d is not None else dt.year
        if acc["min_year"] is None or yr < acc["min_year"]:
            acc["min_year"] = yr
        if acc["max_year"] is None or yr > acc["max_year"]:
            acc["max_year"] = yr
        chk_d = d if d is not None else dt.date()
        if chk_d > today:
            acc["future_date_count"] += 1
    return d, dt


def _finalize_date_acc(acc: dict[str, Any]) -> dict[str, Any]:
    masks = [
        {"mask": mask, "count": cnt}
        for mask, cnt in acc["masks"].most_common(15)
    ]
    return {
        "non_missing_count": acc["non_missing_count"],
        "iso_date_count": acc["iso_date_count"],
        "iso_datetime_utc_z_count": acc["iso_datetime_utc_z_count"],
        "iso_datetime_offset_count": acc["iso_datetime_offset_count"],
        "iso_datetime_naive_count": acc["iso_datetime_naive_count"],
        "other_format_count": acc["other_format_count"],
        "invalid_date_count": acc["invalid_date_count"],
        "non_midnight_utc_z_count": acc["non_midnight_utc_z_count"],
        "future_date_count": acc["future_date_count"],
        "min_year": acc["min_year"],
        "max_year": acc["max_year"],
        "format_masks": masks,
    }


def _init_sqlite_dedup(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA synchronous = OFF;")
    conn.execute("PRAGMA journal_mode = OFF;")
    conn.execute("PRAGMA cache_size = -32000;")  # ~32 MB cache
    conn.execute("CREATE TABLE row_hashes (h BLOB PRIMARY KEY, cnt INTEGER NOT NULL);")
    return conn


def profile_datasets_stdlib(
    data_dir: Path,
    memory_getter: Any,
) -> dict[str, Any]:
    """Profile all expected CohortIQ CSV files using streaming Python stdlib + SQLite."""
    t_total_start = time.perf_counter()
    today = date.today()
    report: dict[str, Any] = {
        "metadata": {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "data_directory": data_dir.name,
            "engine": "stdlib_streaming",
            "python_version": sys.version.split()[0],
            "memory_limit": "streaming_low_mem",
            "threads": 1,
            "sqlite_version": sqlite3.sqlite_version,
        },
        "missing_files": [],
        "datasets": {},
        "referential_integrity": {},
        "clinical_findings": {},
        "performance": {},
    }

    # Hashed patient IDs (never raw UUID strings).
    patient_exact_hashes: set[bytes] = set()
    patient_lower_hashes: set[bytes] = set()
    patients_loaded = False

    with tempfile.TemporaryDirectory(prefix="cohortiq_stdlib_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        open_sqlite_conns: list[sqlite3.Connection] = []
        try:
            _run_stdlib_loop(
                data_dir=data_dir,
                tmp_path=tmp_path,
                report=report,
                today=today,
                memory_getter=memory_getter,
                patient_exact_hashes=patient_exact_hashes,
                patient_lower_hashes=patient_lower_hashes,
                patients_loaded=patients_loaded,
                open_sqlite_conns=open_sqlite_conns,
            )
        finally:
            for c in open_sqlite_conns:
                try:
                    c.close()
                except Exception:
                    pass

    report["performance"] = {
        "total_elapsed_seconds": round(time.perf_counter() - t_total_start, 3),
        "process_memory_final_mb": memory_getter(),
    }
    return report


def _run_stdlib_loop(
    *,
    data_dir: Path,
    tmp_path: Path,
    report: dict[str, Any],
    today: date,
    memory_getter: Any,
    patient_exact_hashes: set[bytes],
    patient_lower_hashes: set[bytes],
    patients_loaded: bool,
    open_sqlite_conns: list[sqlite3.Connection],
) -> None:
    if True:

        for spec in DATASET_SPECS:
            csv_path = data_dir / spec.filename
            if not csv_path.exists():
                report["missing_files"].append(spec.filename)
                report["datasets"][spec.name] = {
                    "filename": spec.filename,
                    "status": "MISSING",
                    "expected_rows": spec.expected_rows,
                    "actual_rows": None,
                }
                continue

            t_start = time.perf_counter()
            file_size_bytes = csv_path.stat().st_size
            dedup_db_path = tmp_path / f"{spec.name}_dedup.sqlite"
            dedup_conn = _init_sqlite_dedup(dedup_db_path)
            overflow_col_dbs: dict[int, sqlite3.Connection] = {}
            open_sqlite_conns.append(dedup_conn)

            # Flush duplicate counts periodically using a small in-memory buffer.
            dup_batch: dict[bytes, int] = {}
            extra_dup_rows = 0
            dup_group_count = 0

            def _flush_dups() -> None:
                nonlocal extra_dup_rows, dup_group_count
                if not dup_batch:
                    return
                dedup_conn.executemany(
                    """
                    INSERT INTO row_hashes (h, cnt) VALUES (?, ?)
                    ON CONFLICT(h) DO UPDATE SET cnt = cnt + excluded.cnt;
                    """,
                    list(dup_batch.items()),
                )
                dup_batch.clear()

            with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.reader(fh)
                try:
                    columns = next(reader)
                except StopIteration:
                    columns = []

                ncols = len(columns)
                null_cnt = [0] * ncols
                ws_only_cnt = [0] * ncols
                padded_cnt = [0] * ncols
                sentinel_cnt = [0] * ncols
                type_flags = [
                    {"bool": 0, "int": 0, "float": 0, "date": 0, "ts_naive": 0, "ts_tz": 0}
                    for _ in range(ncols)
                ]
                # Store 16-byte digests for exact distinct counts without keeping raw PII.
                distinct_hashes: list[set[bytes]] = [set() for _ in range(ncols)]
                distinct_overflow: list[bool] = [False] * ncols
                DISTINCT_IN_MEM_CAP = 250_000

                spec_date_upper = {c.upper() for c in spec.date_columns}
                date_col_indices: dict[int, dict[str, Any]] = {}
                for i, c in enumerate(columns):
                    if c.upper() in spec_date_upper or DATE_COL_HINT_RE.search(c):
                        date_col_indices[i] = _new_date_acc()

                start_idx = _find_col_index(columns, "START")
                stop_idx = _find_col_index(columns, "STOP")
                stop_before_start_date = 0
                stop_before_start_ts = 0

                id_idx = _find_col_index(columns, spec.id_column)
                code_idx = _find_col_index(columns, "CODE")
                desc_idx = _find_col_index(columns, "DESCRIPTION")
                sys_idx = _find_col_index(columns, "SYSTEM")
                val_idx = _find_col_index(columns, "VALUE")
                units_idx = _find_col_index(columns, "UNITS")
                type_idx = _find_col_index(columns, "TYPE")
                cat_idx = _find_col_index(columns, "CATEGORY")

                # Patient-table accumulators
                patient_id_counts: Counter[bytes] = Counter()
                missing_id_count = 0
                padded_id_count = 0
                uuid_format_count = 0
                demo_counters: dict[str, Counter[str]] = {}
                demo_indices: dict[int, str] = {}
                deathdate_idx = _find_col_index(columns, "DEATHDATE")
                patients_with_deathdate = 0
                if spec.is_patient_table:
                    for col_name in ("GENDER", "RACE", "ETHNICITY", "MARITAL"):
                        idx = _find_col_index(columns, col_name)
                        if idx is not None:
                            demo_indices[idx] = columns[idx]
                            demo_counters[columns[idx]] = Counter()

                # FK referential integrity accumulators
                fk_missing = 0
                fk_matched = 0
                fk_orphan = 0
                fk_orphan_ci = 0
                fk_distinct: set[bytes] = set()
                fk_orphan_distinct: set[bytes] = set()

                # Medication (metformin) accumulators
                met_code_desc: dict[tuple[str, str], dict[str, Any]] = {}
                met_patients: set[bytes] = set()
                met_total_rows = 0
                met_brand_only: Counter[tuple[str, str]] = Counter()
                med_code_patterns: Counter[str] = Counter()
                med_code_descs: dict[str, set[str]] = defaultdict(set)

                # Condition (diabetes) accumulators
                diab_groups: dict[tuple[str, str, str], dict[str, Any]] = {}
                t2d_patients: set[bytes] = set()
                cond_systems: Counter[str] = Counter()
                cond_code_patterns: Counter[str] = Counter()

                # Observation (HbA1c + units) accumulators
                obs_type_dist: Counter[str] = Counter()
                obs_cat_dist: Counter[str] = Counter()
                obs_numeric_missing_units = 0
                obs_numeric_non_numeric_val = 0
                obs_text_numeric_val = 0
                obs_units_top: Counter[str] = Counter()
                obs_code_units: dict[str, dict[str, Any]] = {}
                obs_code_descs: dict[str, set[str]] = defaultdict(set)
                obs_unit_norm_map: dict[str, Counter[str]] = defaultdict(Counter)
                hba1c_groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
                hba1c_val_masks: Counter[str] = Counter()
                hba1c_padded_units = 0
                hba1c_missing_units = 0

                ragged_short_rows = 0
                ragged_long_rows = 0
                row_count = 0

                # Overflow SQLite connections initialized lazily for >250k distinct cols.

                for raw_row in reader:
                    row_count += 1
                    rlen = len(raw_row)
                    if rlen < ncols:
                        ragged_short_rows += 1
                        row = raw_row + [""] * (ncols - rlen)
                    elif rlen > ncols:
                        ragged_long_rows += 1
                        row = raw_row[:ncols]
                    else:
                        row = raw_row

                    # Exact duplicate hash tracking
                    rh = _hash_row(row)
                    dup_batch[rh] = dup_batch.get(rh, 0) + 1
                    if len(dup_batch) >= 50_000:
                        _flush_dups()

                    # Column-level quality & type inference
                    parsed_start_d: date | None = None
                    parsed_stop_d: date | None = None
                    parsed_start_dt: datetime | None = None
                    parsed_stop_dt: datetime | None = None

                    for i in range(ncols):
                        val = row[i]
                        if val == "":
                            null_cnt[i] += 1
                            continue
                        trimmed = val.strip()
                        if trimmed == "":
                            ws_only_cnt[i] += 1
                            continue
                        if val != trimmed:
                            padded_cnt[i] += 1
                        low = trimmed.lower()
                        if low in SENTINEL_NULLS:
                            sentinel_cnt[i] += 1

                        # Exact distinct count via 16-byte hash
                        h16 = _hash16(val)
                        if not distinct_overflow[i]:
                            s = distinct_hashes[i]
                            s.add(h16)
                            if len(s) > DISTINCT_IN_MEM_CAP:
                                distinct_overflow[i] = True
                                odb = sqlite3.connect(str(tmp_path / f"{spec.name}_c{i}.sqlite"))
                                odb.execute("PRAGMA synchronous = OFF;")
                                odb.execute("PRAGMA journal_mode = OFF;")
                                odb.execute("CREATE TABLE d (h BLOB PRIMARY KEY);")
                                odb.executemany("INSERT OR IGNORE INTO d VALUES (?);", [(x,) for x in s])
                                s.clear()
                                overflow_col_dbs[i] = odb
                                open_sqlite_conns.append(odb)
                        else:
                            overflow_col_dbs[i].execute("INSERT OR IGNORE INTO d VALUES (?);", (h16,))

                        # Full-scan type inference
                        tf = type_flags[i]
                        if low in BOOL_STRS:
                            tf["bool"] += 1
                        if INT_RE.match(trimmed):
                            tf["int"] += 1
                            tf["float"] += 1
                        elif FLOAT_RE.match(trimmed):
                            tf["float"] += 1

                        if i in date_col_indices:
                            d, dt = _update_date_acc(date_col_indices[i], trimmed, today)
                            if d is not None or dt is not None:
                                if ISO_DATE_RE.match(trimmed):
                                    tf["date"] += 1
                                elif ISO_DT_Z_RE.match(trimmed) or ISO_DT_OFF_RE.match(trimmed):
                                    tf["ts_tz"] += 1
                                elif dt is not None and dt.tzinfo is not None:
                                    tf["ts_tz"] += 1
                                else:
                                    tf["ts_naive"] += 1
                            if i == start_idx:
                                parsed_start_d, parsed_start_dt = d, dt
                            elif i == stop_idx:
                                parsed_stop_d, parsed_stop_dt = d, dt

                    # START / STOP chronology
                    if parsed_start_d is not None and parsed_stop_d is not None:
                        if parsed_stop_d < parsed_start_d:
                            stop_before_start_date += 1
                    if parsed_start_dt is not None and parsed_stop_dt is not None:
                        # Only compare directly if tz-awareness matches (UTC normalized).
                        if (parsed_start_dt.tzinfo is None) == (parsed_stop_dt.tzinfo is None):
                            if parsed_stop_dt < parsed_start_dt:
                                stop_before_start_ts += 1

                    # Patient table checks
                    if spec.is_patient_table:
                        if id_idx is not None:
                            raw_id = row[id_idx]
                            tid = raw_id.strip()
                            if tid == "":
                                missing_id_count += 1
                            else:
                                if raw_id != tid:
                                    padded_id_count += 1
                                if UUID_FULL_RE.match(tid):
                                    uuid_format_count += 1
                                hid = _hash16(tid)
                                patient_id_counts[hid] += 1
                                patient_exact_hashes.add(hid)
                                patient_lower_hashes.add(_hash16(tid.lower()))
                        for didx, cname in demo_indices.items():
                            dval = row[didx].strip() or "<NULL/BLANK>"
                            demo_counters[cname][dval] += 1
                        if deathdate_idx is not None and row[deathdate_idx].strip() != "":
                            patients_with_deathdate += 1

                    # Referential integrity checks for clinical tables
                    elif patients_loaded and id_idx is not None:
                        tfk = row[id_idx].strip()
                        if tfk == "":
                            fk_missing += 1
                        else:
                            hfk = _hash16(tfk)
                            fk_distinct.add(hfk)
                            if hfk in patient_exact_hashes:
                                fk_matched += 1
                            else:
                                fk_orphan += 1
                                fk_orphan_distinct.add(hfk)
                                if _hash16(tfk.lower()) in patient_lower_hashes:
                                    fk_orphan_ci += 1

                    # Medications (metformin) profiling
                    if spec.name == "medications" and code_idx is not None and desc_idx is not None:
                        c_trim = row[code_idx].strip()
                        d_trim = row[desc_idx].strip()
                        if c_trim == "":
                            med_code_patterns["MISSING"] += 1
                        elif DIGITS_ONLY_RE.match(c_trim):
                            med_code_patterns["DIGITS_ONLY"] += 1
                        else:
                            med_code_patterns["OTHER"] += 1
                        if c_trim != "":
                            med_code_descs[c_trim].add(d_trim.lower())

                        d_low = d_trim.lower()
                        if "metformin" in d_low:
                            met_total_rows += 1
                            pid_h = _hash16(row[id_idx].strip()) if id_idx is not None else b""
                            met_patients.add(pid_h)
                            key = (c_trim or "<NULL/BLANK>", d_trim or "<NULL/BLANK>")
                            entry = met_code_desc.get(key)
                            if entry is None:
                                entry = {
                                    "code": key[0],
                                    "description": key[1],
                                    "row_count": 0,
                                    "patients": set(),
                                    "missing_start_count": 0,
                                    "missing_stop_count": 0,
                                    "is_combination_product": "/" in key[1],
                                }
                                met_code_desc[key] = entry
                            entry["row_count"] += 1
                            entry["patients"].add(pid_h)
                            if start_idx is not None and row[start_idx].strip() == "":
                                entry["missing_start_count"] += 1
                            if stop_idx is not None and row[stop_idx].strip() == "":
                                entry["missing_stop_count"] += 1
                        elif METFORMIN_BRAND_RE.search(d_low):
                            met_brand_only[(c_trim or "<NULL/BLANK>", d_trim or "<NULL/BLANK>")] += 1

                    # Conditions (diabetes) profiling
                    if spec.name == "conditions" and code_idx is not None and desc_idx is not None:
                        c_trim = row[code_idx].strip()
                        d_trim = row[desc_idx].strip()
                        s_trim = row[sys_idx].strip() if sys_idx is not None else "<NO_SYSTEM_COL>"
                        if sys_idx is not None:
                            cond_systems[s_trim or "<NULL/BLANK>"] += 1
                        if c_trim == "":
                            cond_code_patterns["MISSING"] += 1
                        elif DIGITS_ONLY_RE.match(c_trim):
                            cond_code_patterns["DIGITS_ONLY"] += 1
                        else:
                            cond_code_patterns["OTHER"] += 1

                        if c_trim == TYPE2_DIABETES_SNOMED_CODE or DIABETES_RE.search(d_trim.lower()):
                            pid_h = _hash16(row[id_idx].strip()) if id_idx is not None else b""
                            if c_trim == TYPE2_DIABETES_SNOMED_CODE:
                                t2d_patients.add(pid_h)
                            key = (
                                s_trim or "<NULL/BLANK>",
                                c_trim or "<NULL/BLANK>",
                                d_trim or "<NULL/BLANK>",
                            )
                            entry = diab_groups.get(key)
                            if entry is None:
                                entry = {
                                    "system": key[0],
                                    "code": key[1],
                                    "description": key[2],
                                    "row_count": 0,
                                    "patients": set(),
                                    "missing_start_count": 0,
                                    "missing_stop_count": 0,
                                }
                                diab_groups[key] = entry
                            entry["row_count"] += 1
                            entry["patients"].add(pid_h)
                            if start_idx is not None and row[start_idx].strip() == "":
                                entry["missing_start_count"] += 1
                            if stop_idx is not None and row[stop_idx].strip() == "":
                                entry["missing_stop_count"] += 1

                    # Observations (HbA1c + unit variations) profiling
                    if (
                        spec.name == "observations"
                        and code_idx is not None
                        and desc_idx is not None
                        and val_idx is not None
                        and units_idx is not None
                    ):
                        c_trim = row[code_idx].strip()
                        d_trim = row[desc_idx].strip()
                        v_raw = row[val_idx]
                        v_trim = v_raw.strip()
                        u_raw = row[units_idx]
                        u_trim = u_raw.strip()
                        u_disp = u_raw if u_raw != "" else "<NULL/BLANK>"
                        t_trim = row[type_idx].strip() if type_idx is not None else "<NO_TYPE_COL>"
                        cat_trim = row[cat_idx].strip() if cat_idx is not None else "<NO_CATEGORY_COL>"

                        if type_idx is not None:
                            obs_type_dist[t_trim or "<NULL/BLANK>"] += 1
                        if cat_idx is not None:
                            obs_cat_dist[cat_trim or "<NULL/BLANK>"] += 1
                        obs_units_top[u_disp] += 1

                        if u_trim != "":
                            obs_unit_norm_map[u_trim.lower()][u_raw] += 1

                        c_key = c_trim or "<NULL/BLANK>"
                        d_key = d_trim or "<NULL/BLANK>"
                        if c_trim != "":
                            obs_code_descs[c_trim].add(d_trim.lower())

                        cu = obs_code_units.get(c_key)
                        if cu is None:
                            cu = {"code": c_key, "descriptions": set(), "units": Counter()}
                            obs_code_units[c_key] = cu
                        cu["descriptions"].add(d_key)
                        cu["units"][u_disp] += 1

                        # Numeric / type consistency checks
                        v_num: float | None = None
                        if v_trim != "":
                            try:
                                v_num = float(v_trim)
                            except ValueError:
                                v_num = None
                        t_low = t_trim.lower()
                        if t_low == "numeric":
                            if u_trim == "":
                                obs_numeric_missing_units += 1
                            if v_trim != "" and v_num is None:
                                obs_numeric_non_numeric_val += 1
                        elif t_low == "text" and v_num is not None:
                            obs_text_numeric_val += 1

                        # HbA1c filter
                        if c_trim == HBA1C_LOINC_CODE or HBA1C_RE.search(d_trim.lower()):
                            if u_raw != u_trim:
                                hba1c_padded_units += 1
                            if u_trim == "":
                                hba1c_missing_units += 1
                            if v_trim != "":
                                hba1c_val_masks[_mask_format(v_trim)] += 1
                            pid_h = _hash16(row[id_idx].strip()) if id_idx is not None else b""
                            hkey = (c_key, d_key, u_disp, t_trim or "<NULL/BLANK>")
                            he = hba1c_groups.get(hkey)
                            if he is None:
                                he = {
                                    "code": hkey[0],
                                    "description": hkey[1],
                                    "units_raw": hkey[2],
                                    "type": hkey[3],
                                    "row_count": 0,
                                    "patients": set(),
                                    "missing_value_count": 0,
                                    "numeric_vals": [],
                                    "non_numeric_value_count": 0,
                                    "negative_value_count": 0,
                                    "above_20_value_count": 0,
                                    "exact_5_7_count": 0,
                                }
                                hba1c_groups[hkey] = he
                            he["row_count"] += 1
                            he["patients"].add(pid_h)
                            if v_trim == "":
                                he["missing_value_count"] += 1
                            elif v_num is None:
                                he["non_numeric_value_count"] += 1
                            else:
                                he["numeric_vals"].append(v_num)
                                if v_num < 0:
                                    he["negative_value_count"] += 1
                                if v_num > 20:
                                    he["above_20_value_count"] += 1
                                if v_num == 5.7:
                                    he["exact_5_7_count"] += 1

            # Finalize duplicate counts
            _flush_dups()
            dedup_row = dedup_conn.execute(
                "SELECT COALESCE(SUM(cnt - 1), 0), COALESCE(COUNT(*), 0) FROM row_hashes WHERE cnt > 1;"
            ).fetchone()
            extra_dup_rows = int(dedup_row[0])
            dup_group_count = int(dedup_row[1])
            dedup_conn.close()
            dedup_db_path.unlink(missing_ok=True)

            # Finalize distinct counts (merge SQLite overflow DBs)
            distinct_counts: list[int] = []
            for i in range(ncols):
                if distinct_overflow[i]:
                    odb = overflow_col_dbs[i]
                    dcnt = int(odb.execute("SELECT COUNT(*) FROM d;").fetchone()[0])
                    odb.close()
                    (tmp_path / f"{spec.name}_c{i}.sqlite").unlink(missing_ok=True)
                    distinct_counts.append(dcnt)
                else:
                    distinct_counts.append(len(distinct_hashes[i]))

            # Build column quality & inferred schema
            inferred_cols = []
            column_stats = []
            for i, col in enumerate(columns):
                missing_total = null_cnt[i] + ws_only_cnt[i]
                non_missing = row_count - missing_total
                inferred_cols.append(
                    {"name": col, "inferred_type": _infer_sql_type(type_flags[i], non_missing)}
                )
                column_stats.append(
                    {
                        "column": col,
                        "sensitive": col.upper() in SENSITIVE_COLUMN_NAMES,
                        "null_or_empty_count": null_cnt[i],
                        "whitespace_only_count": ws_only_cnt[i],
                        "missing_count": missing_total,
                        "missing_pct": round((missing_total / row_count) * 100.0, 4) if row_count else 0.0,
                        "leading_or_trailing_ws_count": padded_cnt[i],
                        "sentinel_string_count": sentinel_cnt[i],
                        "distinct_non_null_count": distinct_counts[i],
                    }
                )

            date_profiles: dict[str, Any] = {
                columns[i]: _finalize_date_acc(acc)
                for i, acc in date_col_indices.items()
            }
            if start_idx is not None and stop_idx is not None:
                date_profiles["_chronology"] = {
                    "stop_before_start_calendar_date_count": stop_before_start_date,
                    "stop_before_start_timestamp_count": stop_before_start_ts,
                }

            ds_report: dict[str, Any] = {
                "filename": spec.filename,
                "status": "OK",
                "file_size_bytes": file_size_bytes,
                "file_size_mb": round(file_size_bytes / (1024 * 1024), 2),
                "expected_rows": spec.expected_rows,
                "actual_rows": row_count,
                "row_count_diff": row_count - spec.expected_rows,
                "row_count_matches_expected": row_count == spec.expected_rows,
                "column_count": ncols,
                "columns": columns,
                "ragged_short_rows": ragged_short_rows,
                "ragged_long_rows": ragged_long_rows,
                "inferred_schema": {"sample_size": row_count, "columns": inferred_cols},
                "column_quality": column_stats,
                "duplicates": {
                    "extra_duplicate_rows": extra_dup_rows,
                    "duplicated_distinct_groups": dup_group_count,
                },
                "date_profiles": date_profiles,
            }

            if spec.is_patient_table:
                patients_loaded = True
                dup_ids = sum(1 for c in patient_id_counts.values() if c > 1)
                extra_id_rows = sum(c - 1 for c in patient_id_counts.values() if c > 1)
                non_missing_ids = row_count - missing_id_count
                ds_report["patient_identifier_check"] = {
                    "present": id_idx is not None,
                    "column": spec.id_column if id_idx is None else columns[id_idx],
                    "total_rows": row_count,
                    "missing_id_count": missing_id_count,
                    "distinct_trimmed_id_count": len(patient_id_counts),
                    "duplicate_id_value_count": dup_ids,
                    "extra_rows_with_duplicate_id": extra_id_rows,
                    "padded_id_count": padded_id_count,
                    "uuid_format_count": uuid_format_count,
                    "non_uuid_format_count": non_missing_ids - uuid_format_count,
                    "is_unique_primary_key": missing_id_count == 0 and dup_ids == 0,
                }
                demo_summary: dict[str, Any] = {
                    cname: [
                        {"value": v, "count": c} for v, c in cnt.most_common(20)
                    ]
                    for cname, cnt in demo_counters.items()
                }
                if deathdate_idx is not None:
                    demo_summary["patients_with_deathdate_count"] = patients_with_deathdate
                ds_report["demographics_summary"] = demo_summary
            elif patients_loaded and id_idx is not None:
                report["referential_integrity"][spec.name] = {
                    "checked": True,
                    "fk_column": columns[id_idx],
                    "pk_column": "Id",
                    "total_rows": row_count,
                    "missing_fk_rows": fk_missing,
                    "matched_rows": fk_matched,
                    "orphan_rows": fk_orphan,
                    "orphan_case_insensitive_matches": fk_orphan_ci,
                    "distinct_fk_patients": len(fk_distinct),
                    "distinct_orphan_patients": len(fk_orphan_distinct),
                }

            elapsed = round(time.perf_counter() - t_start, 3)
            ds_report["elapsed_seconds"] = elapsed
            ds_report["memory_after_mb"] = memory_getter()
            report["datasets"][spec.name] = ds_report

            # Populate clinical findings
            if spec.name == "medications" and code_idx is not None and desc_idx is not None:
                met_items = sorted(
                    met_code_desc.values(),
                    key=lambda x: (-x["row_count"], x["code"]),
                )
                report["clinical_findings"]["metformin"] = {
                    "checked": True,
                    "total_metformin_rows": met_total_rows,
                    "total_distinct_metformin_patients": len(met_patients),
                    "combination_product_row_count": sum(
                        x["row_count"] for x in met_items if x["is_combination_product"]
                    ),
                    "distinct_code_description_pairs": len(met_items),
                    "codes_with_multiple_descriptions_in_table": sum(
                        1 for ds in med_code_descs.values() if len(ds) > 1
                    ),
                    "code_format_distribution": [
                        {"pattern": k, "row_count": v}
                        for k, v in med_code_patterns.most_common()
                    ],
                    "metformin_code_descriptions": [
                        {
                            "code": x["code"],
                            "description": x["description"],
                            "row_count": x["row_count"],
                            "distinct_patients": len(x["patients"]),
                            "missing_start_count": x["missing_start_count"],
                            "missing_stop_count": x["missing_stop_count"],
                            "is_combination_product": x["is_combination_product"],
                        }
                        for x in met_items
                    ],
                    "brand_only_without_metformin_keyword": [
                        {"code": k[0], "description": k[1], "row_count": v}
                        for k, v in met_brand_only.most_common()
                    ],
                    "elapsed_seconds": elapsed,
                }

            if spec.name == "conditions" and code_idx is not None and desc_idx is not None:
                diab_items = sorted(
                    diab_groups.values(),
                    key=lambda x: (-x["row_count"], x["code"]),
                )
                t2d_rows = sum(
                    x["row_count"]
                    for x in diab_items
                    if x["code"] == TYPE2_DIABETES_SNOMED_CODE
                )
                report["clinical_findings"]["diabetes_conditions"] = {
                    "checked": True,
                    "target_snomed_code": TYPE2_DIABETES_SNOMED_CODE,
                    "target_code_present": t2d_rows > 0,
                    "target_code_row_count": t2d_rows,
                    "target_code_distinct_patients": len(t2d_patients),
                    "system_distribution": [
                        {"system": k, "row_count": v}
                        for k, v in cond_systems.most_common()
                    ],
                    "code_format_distribution": [
                        {"pattern": k, "row_count": v}
                        for k, v in cond_code_patterns.most_common()
                    ],
                    "diabetes_related_codes": [
                        {
                            "system": x["system"],
                            "code": x["code"],
                            "description": x["description"],
                            "row_count": x["row_count"],
                            "distinct_patients": len(x["patients"]),
                            "missing_start_count": x["missing_start_count"],
                            "missing_stop_count": x["missing_stop_count"],
                        }
                        for x in diab_items
                    ],
                    "elapsed_seconds": elapsed,
                }

            if (
                spec.name == "observations"
                and code_idx is not None
                and desc_idx is not None
                and val_idx is not None
                and units_idx is not None
            ):
                multi_unit_list = []
                for entry in obs_code_units.values():
                    if len(entry["units"]) > 1:
                        multi_unit_list.append(
                            {
                                "code": entry["code"],
                                "descriptions": sorted(entry["descriptions"]),
                                "unit_count": len(entry["units"]),
                                "units": [
                                    {"unit_raw": u, "row_count": cnt}
                                    for u, cnt in entry["units"].most_common()
                                ],
                            }
                        )
                multi_unit_list.sort(
                    key=lambda x: sum(u["row_count"] for u in x["units"]),
                    reverse=True,
                )

                unit_variants = []
                for norm_u, raw_cnts in sorted(obs_unit_norm_map.items()):
                    if len(raw_cnts) > 1:
                        for raw_u, cnt in raw_cnts.most_common():
                            unit_variants.append(
                                {
                                    "unit_normalized": norm_u,
                                    "unit_raw": raw_u,
                                    "row_count": cnt,
                                }
                            )

                hb_list = []
                for he in sorted(
                    hba1c_groups.values(),
                    key=lambda x: (-x["row_count"], x["code"]),
                ):
                    vals = sorted(he["numeric_vals"])
                    hb_list.append(
                        {
                            "code": he["code"],
                            "description": he["description"],
                            "units_raw": he["units_raw"],
                            "type": he["type"],
                            "row_count": he["row_count"],
                            "distinct_patients": len(he["patients"]),
                            "missing_value_count": he["missing_value_count"],
                            "numeric_value_count": len(vals),
                            "non_numeric_value_count": he["non_numeric_value_count"],
                            "min_numeric": round(vals[0], 4) if vals else None,
                            "p05_numeric": _quantile(vals, 0.05),
                            "median_numeric": _quantile(vals, 0.50),
                            "p95_numeric": _quantile(vals, 0.95),
                            "max_numeric": round(vals[-1], 4) if vals else None,
                            "negative_value_count": he["negative_value_count"],
                            "above_20_value_count": he["above_20_value_count"],
                            "exact_5_7_count": he["exact_5_7_count"],
                        }
                    )

                report["clinical_findings"]["observations_and_hba1c"] = {
                    "checked": True,
                    "target_loinc_code": HBA1C_LOINC_CODE,
                    "distinct_observation_codes": len(obs_code_units),
                    "codes_with_multiple_descriptions": sum(
                        1 for ds in obs_code_descs.values() if len(ds) > 1
                    ),
                    "type_distribution": [
                        {"type": k, "row_count": v}
                        for k, v in obs_type_dist.most_common()
                    ],
                    "category_distribution": [
                        {"category": k, "row_count": v}
                        for k, v in obs_cat_dist.most_common()
                    ],
                    "value_quality_checks": {
                        "numeric_type_missing_units_count": obs_numeric_missing_units,
                        "numeric_type_non_numeric_value_count": obs_numeric_non_numeric_val,
                        "text_type_numeric_value_count": obs_text_numeric_val,
                    },
                    "hba1c_unit_whitespace_check": {
                        "padded_units_count": hba1c_padded_units,
                        "missing_units_count": hba1c_missing_units,
                    },
                    "hba1c_groups": hb_list,
                    "hba1c_value_format_masks": [
                        {"mask": m, "row_count": c}
                        for m, c in hba1c_val_masks.most_common(20)
                    ],
                    "codes_with_multiple_units_count": len(multi_unit_list),
                    "codes_with_multiple_units": multi_unit_list[:50],
                    "unit_casing_or_whitespace_variants": unit_variants,
                    "top_units": [
                        {"unit_raw": u, "row_count": c}
                        for u, c in obs_units_top.most_common(30)
                    ],
                    "elapsed_seconds": elapsed,
                }

