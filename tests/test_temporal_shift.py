"""Unit and integration tests for CohortIQ Temporal Privacy Verification."""

from __future__ import annotations

import csv
import hashlib
import json
import secrets
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from cohortiq.etl.pipeline import run_etl_pipeline
from cohortiq.privacy.temporal_shift import (
    ALGORITHM_VERSION,
    DATE_FIELD_INVENTORY,
    NoValidOffsetError,
    _PatientDateStats,
    _derive_temporal_shift_subkey,
    _exact_calendar_age,
    _select_patient_offset,
    run_temporal_privacy_verification,
    shift_date_string,
    shift_dataset_dates,
)
from cohortiq.resilience.fixtures import build_alternative_dataset_fixture

PATIENT_HEADERS = [
    "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST", "LAST",
    "SUFFIX", "MAIDEN", "MARITAL", "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE", "ADDRESS",
    "CITY", "STATE", "COUNTY", "ZIP", "LAT", "LON", "HEALTHCARE_EXPENSES", "HEALTHCARE_COVERAGE",
]
COND_HEADERS = ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"]
MED_HEADERS = [
    "START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION",
    "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION",
]
OBS_HEADERS = ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"]


def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class TestTemporalShiftPrimitives(unittest.TestCase):
    def test_date_only_and_timestamp_shifting_without_tz_conversion(self) -> None:
        shifted_d, st_d = shift_date_string("2020-02-28", 2)
        self.assertEqual((shifted_d, st_d), ("2020-03-01", "shifted"))  # 2020 is leap year

        shifted_ts_z, st_ts_z = shift_date_string("2021-01-01T23:59:59Z", -1)
        self.assertEqual((shifted_ts_z, st_ts_z), ("2020-12-31T23:59:59Z", "shifted"))

        shifted_ts_off, st_off = shift_date_string("2022-03-01T00:05:10.123+05:30", 5)
        self.assertEqual((shifted_ts_off, st_off), ("2022-03-06T00:05:10.123+05:30", "shifted"))

        shifted_ts_sp, st_sp = shift_date_string("2022-03-01 12:30:00-04:00", -2)
        self.assertEqual((shifted_ts_sp, st_sp), ("2022-02-27 12:30:00-04:00", "shifted"))

    def test_blank_and_invalid_dates_preserved_verbatim(self) -> None:
        self.assertEqual(shift_date_string("", 10), ("", "blank"))
        self.assertEqual(shift_date_string("   ", 10), ("   ", "blank"))
        self.assertEqual(shift_date_string("2021-02-29", 10), ("2021-02-29", "invalid"))
        self.assertEqual(shift_date_string("not-a-date", -7), ("not-a-date", "invalid"))
        self.assertEqual(shift_date_string("2022-13-01T10:00:00Z", 5), ("2022-13-01T10:00:00Z", "invalid"))

    def test_leap_year_and_overflow_and_no_valid_offset(self) -> None:
        subkey = _derive_temporal_shift_subkey(secrets.token_bytes(32))

        # Both min and max dates at extreme bounds -> no nonzero offset works.
        extreme = _PatientDateStats(birth_date=date(1, 1, 1), min_date=date(1, 1, 1), max_date=date(9999, 12, 31))
        with self.assertRaises(NoValidOffsetError):
            _select_patient_offset(subkey, "SYN-EXTREME", extreme, max_offset_days=30, min_age_years=18)

        # Near lower bound -> must pick a positive offset only (never overflow).
        low = _PatientDateStats(birth_date=date(1, 1, 2), min_date=date(1, 1, 2), max_date=date(1, 1, 10))
        off_low = _select_patient_offset(subkey, "SYN-LOW", low, max_offset_days=30, min_age_years=18)
        self.assertGreater(off_low, 0)
        self.assertEqual((date(1, 1, 2) + timedelta(days=off_low)).year, 1)

        # Exact 18th birthday boundary & Feb 29 leap-day birthday near March 1.
        leap_stats = _PatientDateStats(
            birth_date=date(2000, 2, 29),
            min_date=date(2000, 2, 29),
            max_date=date(2018, 3, 1),
            first_metformin_date=date(2018, 3, 1),
        )
        self.assertEqual(_exact_calendar_age(date(2000, 2, 29), date(2018, 2, 28)), 17)
        self.assertEqual(_exact_calendar_age(date(2000, 2, 29), date(2018, 3, 1)), 18)

        off_leap = _select_patient_offset(subkey, "SYN-LEAP-18", leap_stats, max_offset_days=365, min_age_years=18)
        self.assertNotEqual(off_leap, 0)
        d = timedelta(days=off_leap)
        self.assertGreaterEqual(_exact_calendar_age(date(2000, 2, 29) + d, date(2018, 3, 1) + d), 18)

        # Under-18 by 1 day on leap-year boundary must remain ineligible (< 18).
        under_leap = _PatientDateStats(
            birth_date=date(2000, 2, 29),
            min_date=date(2000, 2, 29),
            max_date=date(2018, 2, 28),
            first_metformin_date=date(2018, 2, 28),
        )
        off_under = _select_patient_offset(subkey, "SYN-LEAP-17", under_leap, max_offset_days=365, min_age_years=18)
        self.assertNotEqual(off_under, 0)
        du = timedelta(days=off_under)
        self.assertLess(_exact_calendar_age(date(2000, 2, 29) + du, date(2018, 2, 28) + du), 18)

    def test_deterministic_offset_reproducibility_and_consistency_across_four_files(self) -> None:
        key_bytes = b"\x42" * 32
        subkey = _derive_temporal_shift_subkey(key_bytes)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            out1 = root / "shifted1"
            out2 = root / "shifted2"

            _write_csv(
                raw / "patients.csv",
                PATIENT_HEADERS,
                [
                    ["SYN-A", "1990-02-28", "", "", "", "", "", "T", "A", "", "", "M", "white", "nonhispanic", "F", "X", "Y", "Z", "S", "C", "", "0", "0", "0", "0"],
                    ["SYN-B", "2000-02-29", "2022-05-01", "", "", "", "", "T", "B", "", "", "S", "white", "nonhispanic", "M", "X", "Y", "Z", "S", "C", "", "0", "0", "0", "0"],
                ],
            )
            _write_csv(
                raw / "conditions.csv",
                COND_HEADERS,
                [
                    ["2018-01-10", "", "SYN-A", "E1", "44054006", "Diabetes"],
                    ["2021-02-29", "2021-03-01", "SYN-B", "E2", "44054006", "Diabetes"],  # invalid date preserved
                ],
            )
            _write_csv(
                raw / "medications.csv",
                MED_HEADERS,
                [
                    ["2018-03-01T14:20:00Z", "2018-04-01T14:20:00Z", "SYN-A", "P", "E1", "860975", "Metformin 500 MG", "1", "0", "1", "1", "", ""],
                    ["2018-02-28T09:00:00Z", "", "SYN-B", "P", "E2", "860975", "Metformin 500 MG", "1", "0", "1", "1", "", ""],
                    ["2019-06-01T08:00:00Z", "2019-05-01T08:00:00Z", "SYN-A", "P", "E3", "314076", "Lisinopril", "1", "0", "1", "1", "", ""],
                ],
            )
            _write_csv(
                raw / "observations.csv",
                OBS_HEADERS,
                [
                    ["2018-03-01T14:20:00Z", "SYN-A", "E1", "4548-4", "HbA1c", "6.2", "%", "numeric"],  # same day
                    ["2018-03-02T08:00:00Z", "SYN-A", "E1", "4548-4", "HbA1c", "6.4", "%", "numeric"],  # strictly after
                    ["2018-03-05T08:00:00+05:30", "SYN-B", "E2", "4548-4", "HbA1c", "7.0", "%", "numeric"],
                ],
            )

            s1 = shift_dataset_dates(source_dir=raw, output_dir=out1, shift_subkey=subkey)
            s2 = shift_dataset_dates(source_dir=raw, output_dir=out2, shift_subkey=subkey)
            self.assertEqual(s1, s2)
            self.assertEqual(s1["patients_processed"], 2)
            self.assertEqual(s1["patients_assigned_nonzero_offset"], 2)
            self.assertEqual(s1["patients_with_zero_offset"], 0)
            self.assertEqual(s1["invalid_dates_preserved_total"], 1)
            self.assertTrue(s1["date_consistency_verified"])
            self.assertTrue(s1["age_eligibility_preservation"]["verified"])
            self.assertTrue(s1["temporal_relationship_preservation"]["verified"])

            # Byte-for-byte reproducible outputs with same secret.
            for fname in ("patients.csv", "conditions.csv", "medications.csv", "observations.csv"):
                self.assertEqual((out1 / fname).read_bytes(), (out2 / fname).read_bytes())

            # Verify identical offset for SYN-A across all 4 files, same-day & later ordering,
            # preserved invalid date for SYN-B, and preserved START > STOP ordering.
            with (out1 / "patients.csv").open(encoding="utf-8") as fh:
                p_rows = {r["Id"]: r for r in csv.DictReader(fh)}
            with (out1 / "conditions.csv").open(encoding="utf-8") as fh:
                c_rows = list(csv.DictReader(fh))
            with (out1 / "medications.csv").open(encoding="utf-8") as fh:
                m_rows = list(csv.DictReader(fh))
            with (out1 / "observations.csv").open(encoding="utf-8") as fh:
                o_rows = list(csv.DictReader(fh))

            delta_a = (date.fromisoformat(p_rows["SYN-A"]["BIRTHDATE"]) - date(1990, 2, 28)).days
            self.assertNotEqual(delta_a, 0)
            self.assertEqual(p_rows["SYN-A"]["DEATHDATE"], "")  # blank preserved
            self.assertEqual(
                (date.fromisoformat(c_rows[0]["START"]) - date(2018, 1, 10)).days, delta_a
            )
            self.assertEqual(c_rows[1]["START"], "2021-02-29")  # invalid preserved verbatim
            self.assertEqual(
                (date.fromisoformat(m_rows[0]["START"][:10]) - date(2018, 3, 1)).days, delta_a
            )
            self.assertTrue(m_rows[0]["START"].endswith("T14:20:00Z"))
            self.assertGreater(m_rows[2]["START"], m_rows[2]["STOP"])  # STOP < START preserved
            self.assertEqual(o_rows[0]["DATE"], m_rows[0]["START"])  # same-day stays same-day
            self.assertGreater(o_rows[1]["DATE"][:10], m_rows[0]["START"][:10])  # after stays after
            self.assertTrue(o_rows[2]["DATE"].endswith("T08:00:00+05:30"))


class TestTemporalPrivacyEndToEnd(unittest.TestCase):
    def test_alternative_dataset_full_verification_agreement_cleanup_and_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            orig_db = root / "orig.db"
            key_path = root / "secret.key"
            out_json = root / "temporal_report.json"
            temp_parent = root / "tmp_work"
            temp_parent.mkdir()

            build_alternative_dataset_fixture(raw)
            run_etl_pipeline(data_dir=raw, db_path=orig_db, reports_dir=None, key_path=key_path)

            orig_db_sha = _sha256(orig_db)
            orig_key_sha = _sha256(key_path)

            report = run_temporal_privacy_verification(
                raw_dir=raw,
                orig_db_path=orig_db,
                key_path=key_path,
                temp_parent=temp_parent,
                output_json=out_json,
                min_free_bytes=1024,
            )

            self.assertEqual(report["status"], "verified")
            self.assertEqual(report["algorithm_version"], ALGORITHM_VERSION)
            self.assertEqual(report["date_field_inventory"], {k: list(v) for k, v in DATE_FIELD_INVENTORY.items()})
            self.assertTrue(report["shifted_etl_reconciled"])
            self.assertEqual(report["mandatory_query"]["original"], {"status": "released", "count": 10})
            self.assertEqual(report["mandatory_query"]["shifted"], {"status": "released", "count": 10})
            self.assertEqual(report["mandatory_query"]["shifted_independent_raw_csv"], {"status": "released", "count": 10})
            self.assertTrue(report["agreement"]["original_vs_shifted_sets_agree"])
            self.assertTrue(report["agreement"]["shifted_sql_vs_independent_raw_agree"])
            self.assertTrue(report["original_warehouse_preserved"])
            self.assertTrue(report["temp_artifacts_cleaned"])
            self.assertEqual(report["transformation"]["patients_with_zero_offset"], 0)
            self.assertTrue(report["transformation"]["age_eligibility_preservation"]["verified"])
            self.assertTrue(report["transformation"]["temporal_relationship_preservation"]["verified"])

            # Original DB & HMAC key untouched byte-for-byte.
            self.assertEqual(_sha256(orig_db), orig_db_sha)
            self.assertEqual(_sha256(key_path), orig_key_sha)

            # Temporary directory completely cleaned up.
            self.assertEqual(list(temp_parent.iterdir()), [])

            # No patient-level identifiers, pseudonyms, offsets, or raw dates in serialized report.
            serialized = out_json.read_text(encoding="utf-8")
            self.assertNotIn("ALT-PT-", serialized)
            self.assertNotIn("pt_", serialized)
            self.assertNotIn(str(root), serialized)
            self.assertEqual(json.loads(serialized)["status"], "verified")

    def test_small_cohort_suppression_hides_counts_and_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            orig_db = root / "orig.db"
            key_path = root / "secret.key"

            # Only 2 eligible patients -> strictly below k = 10 threshold.
            _write_csv(
                raw / "patients.csv",
                PATIENT_HEADERS,
                [
                    ["SM-1", "1985-06-10", "", "", "", "", "", "A", "B", "", "", "M", "white", "nonhispanic", "F", "X", "Y", "Z", "S", "C", "", "0", "0", "0", "0"],
                    ["SM-2", "1990-02-28", "", "", "", "", "", "C", "D", "", "", "S", "white", "nonhispanic", "M", "X", "Y", "Z", "S", "C", "", "0", "0", "0", "0"],
                ],
            )
            _write_csv(
                raw / "conditions.csv",
                COND_HEADERS,
                [
                    ["2020-01-01", "", "SM-1", "E1", "44054006", "Diabetes"],
                    ["2020-01-01", "", "SM-2", "E2", "44054006", "Diabetes"],
                ],
            )
            _write_csv(
                raw / "medications.csv",
                MED_HEADERS,
                [
                    ["2020-02-01T10:00:00Z", "", "SM-1", "P", "E1", "860975", "Metformin 500 MG", "1", "0", "1", "1", "", ""],
                    ["2020-02-01T10:00:00Z", "", "SM-2", "P", "E2", "860975", "Metformin 500 MG", "1", "0", "1", "1", "", ""],
                ],
            )
            _write_csv(
                raw / "observations.csv",
                OBS_HEADERS,
                [
                    ["2020-03-01T10:00:00Z", "SM-1", "E1", "4548-4", "HbA1c", "6.3", "%", "numeric"],
                    ["2020-03-01T10:00:00Z", "SM-2", "E2", "4548-4", "HbA1c", "6.9", "%", "numeric"],
                ],
            )
            run_etl_pipeline(data_dir=raw, db_path=orig_db, reports_dir=None, key_path=key_path)

            report = run_temporal_privacy_verification(
                raw_dir=raw,
                orig_db_path=orig_db,
                key_path=key_path,
                min_free_bytes=1024,
            )
            self.assertEqual(report["mandatory_query"]["original"], {"status": "suppressed", "count": None})
            self.assertEqual(report["mandatory_query"]["shifted"], {"status": "suppressed", "count": None})
            self.assertEqual(report["mandatory_query"]["shifted_independent_raw_csv"], {"status": "suppressed", "count": None})
            self.assertIsNone(report["agreement"]["original_vs_shifted_sets_agree"])
            self.assertIsNone(report["agreement"]["shifted_sql_vs_independent_raw_agree"])

    def test_cleanup_runs_even_on_pipeline_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            orig_db = root / "orig.db"
            key_path = root / "secret.key"
            temp_parent = root / "tmp_fail"
            temp_parent.mkdir()

            build_alternative_dataset_fixture(raw)
            run_etl_pipeline(data_dir=raw, db_path=orig_db, reports_dir=None, key_path=key_path)

            with mock.patch(
                "cohortiq.privacy.temporal_shift.run_etl_pipeline",
                side_effect=RuntimeError("Injected ETL failure"),
            ):
                with self.assertRaises(RuntimeError):
                    run_temporal_privacy_verification(
                        raw_dir=raw,
                        orig_db_path=orig_db,
                        key_path=key_path,
                        temp_parent=temp_parent,
                        min_free_bytes=1024,
                    )

            self.assertEqual(list(temp_parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
