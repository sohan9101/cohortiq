"""Streaming CSV ingestion into the CohortIQ SQLite warehouse.

- Streams all four CSV files row-by-row with batched parameterized inserts.
- Validates required headers, mandatory fields, dates, and patient foreign keys.
- Uses a temporary disk-backed SQLite fingerprint index for exact source-row
  deduplication of `observations.csv` without loading 1.48M rows into RAM.
- Preserves malformed rows in audit counts rather than silently discarding them.
"""

from __future__ import annotations

import csv
import hashlib
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Callable

from cohortiq.etl.audit import AuditRecorder
from cohortiq.etl.normalization import MedicationNormalizer, ObservationNormalizer
from cohortiq.etl.privacy import Pseudonymizer
from cohortiq.etl.validation import (
    SchemaValidationError,
    parse_calendar_date,
    parse_optional_int,
    validate_headers,
)

BATCH_SIZE = 5_000


def _hash_row_exact(raw_row: list[str]) -> bytes:
    """Compute a length-prefixed 256-bit BLAKE2b digest for exact row equivalence."""
    h = hashlib.blake2b(digest_size=32)
    for field in raw_row:
        encoded = field.encode("utf-8", errors="replace")
        h.update(len(encoded).to_bytes(4, "little"))
        h.update(encoded)
    return h.digest()


def _require_csv_file(data_dir: Path, filename: str) -> Path:
    path = data_dir / filename
    if not path.is_file():
        raise SchemaValidationError(f"Required input CSV file is missing: {path}")
    return path


def ingest_patients(
    *,
    conn: sqlite3.Connection,
    data_dir: Path,
    run_id: str,
    pseudonymizer: Pseudonymizer,
    audit: AuditRecorder,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[set[str], float]:
    """Stream and ingest `patients.csv`, returning the set of valid `patient_key` values."""
    t0 = time.perf_counter()
    csv_path = _require_csv_file(data_dir, "patients.csv")
    rec = audit.tables["patients"]
    valid_patient_keys: set[str] = set()
    batch: list[tuple[object, ...]] = []

    def _flush() -> None:
        if not batch:
            return
        conn.executemany(
            """
            INSERT INTO patients (
                patient_key, birth_date, death_date, is_deceased,
                gender, race, ethnicity, marital_status,
                source_row_number, run_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            batch,
        )
        batch.clear()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        col = validate_headers("patients", header)
        expected_len = len(header)  # type: ignore[arg-type]

        for row_num, raw_row in enumerate(reader, start=2):
            rec.source_rows += 1
            if len(raw_row) != expected_len:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="patients",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MALFORMED_ROW_COLUMN_COUNT",
                    action_taken="row_rejected",
                    detail=f"expected={expected_len};actual={len(raw_row)}",
                )
                continue

            raw_id = raw_row[col["Id"]].strip()
            if not raw_id:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="patients",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MISSING_PATIENT_ID",
                    action_taken="row_rejected",
                )
                continue

            birth_date, birth_err = parse_calendar_date(raw_row[col["BIRTHDATE"]])
            if birth_err is not None or birth_date is None:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="patients",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code=f"BIRTHDATE_{birth_err or 'INVALID'}",
                    action_taken="row_rejected",
                )
                continue

            raw_death = raw_row[col["DEATHDATE"]].strip()
            death_date: str | None = None
            corrected = False
            if raw_death == "":
                audit.record_missing_optional("patients", "DEATHDATE")
            else:
                death_date, death_err = parse_calendar_date(raw_death)
                if death_err is not None:
                    death_date = None
                    corrected = True
                    audit.record_event(
                        source_table="patients",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code=f"DEATHDATE_{death_err}",
                        action_taken="death_date_set_null",
                    )
                elif death_date is not None and death_date < birth_date:
                    death_date = None
                    corrected = True
                    audit.record_event(
                        source_table="patients",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code="DEATHDATE_BEFORE_BIRTHDATE",
                        action_taken="death_date_set_null",
                    )

            patient_key = pseudonymizer.pseudonymize(raw_id, domain="patient")
            if patient_key in valid_patient_keys:
                rec.duplicate_rows_removed += 1
                audit.record_event(
                    source_table="patients",
                    source_row_number=row_num,
                    disposition="duplicate_removed",
                    reason_code="DUPLICATE_PATIENT_ID",
                    action_taken="duplicate_row_removed",
                )
                continue

            gender = raw_row[col["GENDER"]].strip() or None
            race = raw_row[col["RACE"]].strip() or None
            ethnicity = raw_row[col["ETHNICITY"]].strip() or None
            marital = raw_row[col["MARITAL"]].strip() or None
            if marital is None:
                audit.record_missing_optional("patients", "MARITAL")

            valid_patient_keys.add(patient_key)
            rec.accepted_rows += 1
            if corrected:
                rec.corrected_rows += 1
            batch.append(
                (
                    patient_key,
                    birth_date,
                    death_date,
                    1 if death_date is not None else 0,
                    gender,
                    race,
                    ethnicity,
                    marital,
                    row_num,
                    run_id,
                )
            )
            if len(batch) >= BATCH_SIZE:
                _flush()

    _flush()
    audit.flush()
    elapsed = round(time.perf_counter() - t0, 3)
    if progress_cb:
        progress_cb(
            f"[patients] source={rec.source_rows:,} accepted={rec.accepted_rows:,} "
            f"rejected={rec.rejected_rows:,} duplicates={rec.duplicate_rows_removed:,} ({elapsed:.2f}s)"
        )
    return valid_patient_keys, elapsed


def ingest_conditions(
    *,
    conn: sqlite3.Connection,
    data_dir: Path,
    run_id: str,
    pseudonymizer: Pseudonymizer,
    valid_patient_keys: set[str],
    audit: AuditRecorder,
    progress_cb: Callable[[str], None] | None = None,
) -> float:
    """Stream and ingest `conditions.csv` with FK validation and date normalization."""
    t0 = time.perf_counter()
    csv_path = _require_csv_file(data_dir, "conditions.csv")
    rec = audit.tables["conditions"]
    batch: list[tuple[object, ...]] = []

    def _flush() -> None:
        if not batch:
            return
        conn.executemany(
            """
            INSERT INTO conditions (
                patient_key, start_date, stop_date, code, description,
                has_invalid_interval, source_row_number, run_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            batch,
        )
        batch.clear()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        col = validate_headers("conditions", header)
        expected_len = len(header)  # type: ignore[arg-type]

        for row_num, raw_row in enumerate(reader, start=2):
            rec.source_rows += 1
            if len(raw_row) != expected_len:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="conditions",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MALFORMED_ROW_COLUMN_COUNT",
                    action_taken="row_rejected",
                    detail=f"expected={expected_len};actual={len(raw_row)}",
                )
                continue

            raw_pid = raw_row[col["PATIENT"]].strip()
            if not raw_pid:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="conditions",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MISSING_PATIENT_ID",
                    action_taken="row_rejected",
                )
                continue

            patient_key = pseudonymizer.pseudonymize(raw_pid, domain="patient")
            if patient_key not in valid_patient_keys:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="conditions",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="UNKNOWN_PATIENT_REFERENCE",
                    action_taken="row_rejected",
                )
                continue

            start_date, start_err = parse_calendar_date(raw_row[col["START"]])
            if start_err is not None or start_date is None:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="conditions",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code=f"START_{start_err or 'INVALID'}",
                    action_taken="row_rejected",
                )
                continue

            code = raw_row[col["CODE"]].strip()
            desc = raw_row[col["DESCRIPTION"]].strip()
            if not code:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="conditions",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MISSING_CODE",
                    action_taken="row_rejected",
                )
                continue

            stop_date: str | None = None
            has_invalid_interval = 0
            corrected = False
            raw_stop = raw_row[col["STOP"]].strip()
            if raw_stop == "":
                audit.record_missing_optional("conditions", "STOP")
            else:
                stop_date, stop_err = parse_calendar_date(raw_stop)
                if stop_err is not None:
                    stop_date = None
                    corrected = True
                    audit.record_event(
                        source_table="conditions",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code=f"STOP_{stop_err}",
                        action_taken="stop_date_set_null",
                        code=code,
                    )
                elif stop_date is not None and stop_date < start_date:
                    stop_date = None
                    has_invalid_interval = 1
                    corrected = True
                    audit.record_event(
                        source_table="conditions",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code="STOP_BEFORE_START",
                        action_taken="stop_date_set_null_start_preserved",
                        code=code,
                    )

            rec.accepted_rows += 1
            if corrected:
                rec.corrected_rows += 1
            batch.append(
                (
                    patient_key,
                    start_date,
                    stop_date,
                    code,
                    desc,
                    has_invalid_interval,
                    row_num,
                    run_id,
                )
            )
            if len(batch) >= BATCH_SIZE:
                _flush()

    _flush()
    audit.flush()
    elapsed = round(time.perf_counter() - t0, 3)
    if progress_cb:
        progress_cb(
            f"[conditions] source={rec.source_rows:,} accepted={rec.accepted_rows:,} "
            f"rejected={rec.rejected_rows:,} corrected={rec.corrected_rows:,} ({elapsed:.2f}s)"
        )
    return elapsed


def ingest_medications(
    *,
    conn: sqlite3.Connection,
    data_dir: Path,
    run_id: str,
    pseudonymizer: Pseudonymizer,
    valid_patient_keys: set[str],
    normalizer: MedicationNormalizer,
    audit: AuditRecorder,
    progress_cb: Callable[[str], None] | None = None,
) -> float:
    """Stream and ingest `medications.csv` preserving valid START when STOP < START."""
    t0 = time.perf_counter()
    csv_path = _require_csv_file(data_dir, "medications.csv")
    rec = audit.tables["medications"]
    batch: list[tuple[object, ...]] = []

    def _flush() -> None:
        if not batch:
            return
        conn.executemany(
            """
            INSERT INTO medications (
                patient_key, start_date, stop_date, code, description,
                generic_name, is_metformin, is_combination_product, mapping_status,
                reason_code, reason_description, dispenses,
                was_stop_corrected, source_row_number, run_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            batch,
        )
        batch.clear()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        col = validate_headers("medications", header)
        expected_len = len(header)  # type: ignore[arg-type]
        reason_code_idx = col.get("REASONCODE")
        reason_desc_idx = col.get("REASONDESCRIPTION")
        dispenses_idx = col.get("DISPENSES")

        for row_num, raw_row in enumerate(reader, start=2):
            rec.source_rows += 1
            if len(raw_row) != expected_len:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="medications",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MALFORMED_ROW_COLUMN_COUNT",
                    action_taken="row_rejected",
                    detail=f"expected={expected_len};actual={len(raw_row)}",
                )
                continue

            raw_pid = raw_row[col["PATIENT"]].strip()
            if not raw_pid:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="medications",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MISSING_PATIENT_ID",
                    action_taken="row_rejected",
                )
                continue

            patient_key = pseudonymizer.pseudonymize(raw_pid, domain="patient")
            if patient_key not in valid_patient_keys:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="medications",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="UNKNOWN_PATIENT_REFERENCE",
                    action_taken="row_rejected",
                )
                continue

            start_date, start_err = parse_calendar_date(raw_row[col["START"]])
            if start_err is not None or start_date is None:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="medications",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code=f"START_{start_err or 'INVALID'}",
                    action_taken="row_rejected",
                )
                continue

            code = raw_row[col["CODE"]].strip()
            desc = raw_row[col["DESCRIPTION"]].strip()
            if not code:
                rec.rejected_rows += 1
                audit.record_event(
                    source_table="medications",
                    source_row_number=row_num,
                    disposition="rejected",
                    reason_code="MISSING_CODE",
                    action_taken="row_rejected",
                )
                continue

            stop_date: str | None = None
            was_stop_corrected = 0
            corrected = False
            raw_stop = raw_row[col["STOP"]].strip()
            if raw_stop == "":
                audit.record_missing_optional("medications", "STOP")
            else:
                stop_date, stop_err = parse_calendar_date(raw_stop)
                if stop_err is not None:
                    stop_date = None
                    was_stop_corrected = 1
                    corrected = True
                    audit.record_event(
                        source_table="medications",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code=f"STOP_{stop_err}",
                        action_taken="stop_date_set_null_start_preserved",
                        code=code,
                    )
                elif stop_date is not None and stop_date < start_date:
                    stop_date = None
                    was_stop_corrected = 1
                    corrected = True
                    audit.record_event(
                        source_table="medications",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code="STOP_BEFORE_START",
                        action_taken="stop_date_set_null_start_preserved",
                        code=code,
                    )

            reason_code = raw_row[reason_code_idx].strip() or None if reason_code_idx is not None else None
            if reason_code_idx is not None and reason_code is None:
                audit.record_missing_optional("medications", "REASONCODE")
            reason_desc = raw_row[reason_desc_idx].strip() or None if reason_desc_idx is not None else None
            if reason_desc_idx is not None and reason_desc is None:
                audit.record_missing_optional("medications", "REASONDESCRIPTION")

            dispenses: int | None = None
            if dispenses_idx is not None:
                disp_raw = raw_row[dispenses_idx]
                dispenses, disp_err = parse_optional_int(disp_raw)
                if disp_err is not None:
                    dispenses = None
                    corrected = True
                    audit.record_event(
                        source_table="medications",
                        source_row_number=row_num,
                        disposition="corrected",
                        reason_code=f"DISPENSES_{disp_err}",
                        action_taken="dispenses_set_null",
                        code=code,
                    )

            med_norm = normalizer.normalize(code, desc)

            rec.accepted_rows += 1
            if corrected:
                rec.corrected_rows += 1
            batch.append(
                (
                    patient_key,
                    start_date,
                    stop_date,
                    code,
                    desc,
                    med_norm.generic_name,
                    med_norm.is_metformin,
                    med_norm.is_combination_product,
                    med_norm.mapping_status,
                    reason_code,
                    reason_desc,
                    dispenses,
                    was_stop_corrected,
                    row_num,
                    run_id,
                )
            )
            if len(batch) >= BATCH_SIZE:
                _flush()

    _flush()
    audit.flush()
    elapsed = round(time.perf_counter() - t0, 3)
    if progress_cb:
        progress_cb(
            f"[medications] source={rec.source_rows:,} accepted={rec.accepted_rows:,} "
            f"rejected={rec.rejected_rows:,} corrected={rec.corrected_rows:,} "
            f"metformin_rows={normalizer.metformin_rows:,} ({elapsed:.2f}s)"
        )
    return elapsed


def ingest_observations(
    *,
    conn: sqlite3.Connection,
    data_dir: Path,
    run_id: str,
    pseudonymizer: Pseudonymizer,
    valid_patient_keys: set[str],
    normalizer: ObservationNormalizer,
    audit: AuditRecorder,
    progress_cb: Callable[[str], None] | None = None,
) -> float:
    """Stream and ingest `observations.csv` with disk-backed exact row deduplication."""
    t0 = time.perf_counter()
    csv_path = _require_csv_file(data_dir, "observations.csv")
    rec = audit.tables["observations"]
    batch: list[tuple[object, ...]] = []

    def _flush() -> None:
        if not batch:
            return
        conn.executemany(
            """
            INSERT INTO observations (
                patient_key, observation_date, code, description,
                observation_type, value_numeric, value_text, is_value_redacted,
                unit_raw, unit_standardized, was_unit_converted, was_unit_sentinel,
                unit_status, clinical_range_flag, source_row_number, run_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            batch,
        )
        batch.clear()

    with tempfile.TemporaryDirectory(prefix="cohortiq_obs_dedup_") as tmp_dir:
        dedup_db_path = Path(tmp_dir) / "obs_hashes.sqlite"
        dedup_conn = sqlite3.connect(str(dedup_db_path))
        try:
            dedup_conn.execute("PRAGMA synchronous = OFF;")
            dedup_conn.execute("PRAGMA journal_mode = OFF;")
            dedup_conn.execute("PRAGMA cache_size = -32000;")
            dedup_conn.execute("CREATE TABLE seen (h BLOB PRIMARY KEY);")

            with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                col = validate_headers("observations", header)
                expected_len = len(header)  # type: ignore[arg-type]

                for row_num, raw_row in enumerate(reader, start=2):
                    rec.source_rows += 1
                    if len(raw_row) != expected_len:
                        rec.rejected_rows += 1
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="rejected",
                            reason_code="MALFORMED_ROW_COLUMN_COUNT",
                            action_taken="row_rejected",
                            detail=f"expected={expected_len};actual={len(raw_row)}",
                        )
                        continue

                    # Exact source-row deduplication (preserves repeated labs with different values).
                    row_fp = _hash_row_exact(raw_row)
                    cur = dedup_conn.execute(
                        "INSERT OR IGNORE INTO seen (h) VALUES (?);", (row_fp,)
                    )
                    if cur.rowcount == 0:
                        rec.duplicate_rows_removed += 1
                        code_hint = raw_row[col["CODE"]].strip() or None
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="duplicate_removed",
                            reason_code="EXACT_DUPLICATE_ROW",
                            action_taken="duplicate_row_removed",
                            code=code_hint,
                        )
                        continue

                    raw_pid = raw_row[col["PATIENT"]].strip()
                    if not raw_pid:
                        rec.rejected_rows += 1
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="rejected",
                            reason_code="MISSING_PATIENT_ID",
                            action_taken="row_rejected",
                        )
                        continue

                    patient_key = pseudonymizer.pseudonymize(raw_pid, domain="patient")
                    if patient_key not in valid_patient_keys:
                        rec.rejected_rows += 1
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="rejected",
                            reason_code="UNKNOWN_PATIENT_REFERENCE",
                            action_taken="row_rejected",
                        )
                        continue

                    obs_date, date_err = parse_calendar_date(raw_row[col["DATE"]])
                    if date_err is not None or obs_date is None:
                        rec.rejected_rows += 1
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="rejected",
                            reason_code=f"DATE_{date_err or 'INVALID'}",
                            action_taken="row_rejected",
                        )
                        continue

                    code = raw_row[col["CODE"]].strip()
                    desc = raw_row[col["DESCRIPTION"]].strip()
                    if not code:
                        rec.rejected_rows += 1
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="rejected",
                            reason_code="MISSING_CODE",
                            action_taken="row_rejected",
                        )
                        continue

                    raw_units = raw_row[col["UNITS"]]
                    if raw_units.strip() == "":
                        audit.record_missing_optional("observations", "UNITS")

                    obs_norm = normalizer.normalize(
                        code=code,
                        raw_value=raw_row[col["VALUE"]],
                        raw_units=raw_units,
                        raw_type=raw_row[col["TYPE"]],
                    )
                    if not obs_norm.accepted:
                        rec.rejected_rows += 1
                        disposition = (
                            "quarantined"
                            if "UNIT" in (obs_norm.reject_reason or "")
                            else "rejected"
                        )
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition=disposition,
                            reason_code=obs_norm.reject_reason or "OBSERVATION_REJECTED",
                            action_taken="row_quarantined" if disposition == "quarantined" else "row_rejected",
                            code=code,
                            detail=obs_norm.reject_detail,
                        )
                        continue

                    was_corrected = False
                    if obs_norm.was_unit_sentinel:
                        was_corrected = True
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="corrected",
                            reason_code="UNIT_SENTINEL_NULL",
                            action_taken="unit_set_null",
                            code=code,
                        )
                    if obs_norm.was_unit_converted:
                        was_corrected = True
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="corrected",
                            reason_code="UNIT_CONVERTED",
                            action_taken=f"converted_to_{obs_norm.unit_standardized}",
                            code=code,
                            detail=f"from={obs_norm.unit_raw};to={obs_norm.unit_standardized}",
                        )
                    if obs_norm.is_value_redacted:
                        was_corrected = True
                        audit.record_event(
                            source_table="observations",
                            source_row_number=row_num,
                            disposition="redacted",
                            reason_code="NON_ALLOWLISTED_TEXT_VALUE",
                            action_taken="value_text_set_null",
                            code=code,
                        )

                    rec.accepted_rows += 1
                    if was_corrected:
                        rec.corrected_rows += 1

                    batch.append(
                        (
                            patient_key,
                            obs_date,
                            code,
                            desc,
                            obs_norm.observation_type,
                            obs_norm.value_numeric,
                            obs_norm.value_text,
                            obs_norm.is_value_redacted,
                            obs_norm.unit_raw,
                            obs_norm.unit_standardized,
                            obs_norm.was_unit_converted,
                            obs_norm.was_unit_sentinel,
                            obs_norm.unit_status,
                            obs_norm.clinical_range_flag,
                            row_num,
                            run_id,
                        )
                    )
                    if len(batch) >= BATCH_SIZE:
                        _flush()

                    if progress_cb and rec.source_rows % 250_000 == 0:
                        progress_cb(
                            f"[observations] processed {rec.source_rows:,} rows "
                            f"(accepted={rec.accepted_rows:,}, duplicates={rec.duplicate_rows_removed:,}, "
                            f"rejected/quarantined={rec.rejected_rows:,})"
                        )
        finally:
            dedup_conn.close()

    _flush()
    audit.flush()
    elapsed = round(time.perf_counter() - t0, 3)
    if progress_cb:
        progress_cb(
            f"[observations] source={rec.source_rows:,} accepted={rec.accepted_rows:,} "
            f"rejected={rec.rejected_rows:,} duplicates={rec.duplicate_rows_removed:,} "
            f"corrected={rec.corrected_rows:,} ({elapsed:.2f}s)"
        )
    return elapsed
