"""Unit tests for the CohortIQ privacy-safe profiler (stdlib unittest)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cohortiq.profiler import (
    UUID_PATTERN,
    profile_datasets,
    render_markdown_report,
    save_report,
)


def _write_synthetic_dataset(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "patients.csv").write_text(
        "Id,BIRTHDATE,DEATHDATE,GENDER,RACE,ETHNICITY,FIRST,LAST,ADDRESS\n"
        "11111111-1111-1111-1111-111111111111,1970-01-15,,M,white,nonhispanic,Alice,Test,123 Main\n"
        "22222222-2222-2222-2222-222222222222,1985-06-20,,F,asian,nonhispanic,Bob,Test,456 Oak\n"
        "22222222-2222-2222-2222-222222222222,1985-06-20,,F,asian,nonhispanic,Bob,Test,456 Oak\n",
        encoding="utf-8",
    )
    (data_dir / "conditions.csv").write_text(
        "START,STOP,PATIENT,ENCOUNTER,SYSTEM,CODE,DESCRIPTION\n"
        "2020-01-01,,11111111-1111-1111-1111-111111111111,e1,SNOMED-CT,44054006,Diabetes mellitus type 2 (disorder)\n"
        "2020-01-05,2020-01-02,99999999-9999-9999-9999-999999999999,e2,SNOMED-CT,15777000,Prediabetes\n",
        encoding="utf-8",
    )
    (data_dir / "medications.csv").write_text(
        "START,STOP,PATIENT,PAYER,ENCOUNTER,CODE,DESCRIPTION\n"
        "2021-03-10T08:30:00Z,,11111111-1111-1111-1111-111111111111,p1,e1,860975,24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet\n"
        "not-a-date,,22222222-2222-2222-2222-222222222222,p1,e2,861004,Metformin hydrochloride 500 MG Oral Tablet\n",
        encoding="utf-8",
    )
    (data_dir / "observations.csv").write_text(
        "DATE,PATIENT,ENCOUNTER,CATEGORY,CODE,DESCRIPTION,VALUE,UNITS,TYPE\n"
        "2021-05-01T10:00:00Z,11111111-1111-1111-1111-111111111111,e1,laboratory,4548-4,Hemoglobin A1c/Hemoglobin.total in Blood,6.2,%,numeric\n"
        "2021-06-01T10:00:00Z,11111111-1111-1111-1111-111111111111,e1,laboratory,4548-4,Hemoglobin A1c/Hemoglobin.total in Blood,44,mmol/mol,numeric\n"
        "2021-06-02T10:00:00Z,22222222-2222-2222-2222-222222222222,e2,laboratory,2339-0,Glucose,95,mg/dL,numeric\n"
        "2021-06-03T10:00:00Z,22222222-2222-2222-2222-222222222222,e2,laboratory,2339-0,Glucose,5.3,mmol/L,numeric\n",
        encoding="utf-8",
    )


class TestProfiler(unittest.TestCase):
    def test_profile_datasets_privacy_and_aggregates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "raw"
            out_dir = tmp_path / "reports"
            _write_synthetic_dataset(data_dir)

            report = profile_datasets(data_dir=data_dir)
            self.assertEqual(report["missing_files"], [])
            self.assertEqual(report["datasets"]["patients"]["actual_rows"], 3)
            self.assertEqual(report["datasets"]["patients"]["duplicates"]["extra_duplicate_rows"], 1)
            self.assertEqual(
                report["datasets"]["patients"]["patient_identifier_check"]["duplicate_id_value_count"], 1
            )
            self.assertEqual(report["referential_integrity"]["conditions"]["orphan_rows"], 1)
            self.assertEqual(
                report["datasets"]["conditions"]["date_profiles"]["_chronology"]["stop_before_start_calendar_date_count"],
                1,
            )
            self.assertEqual(report["datasets"]["medications"]["date_profiles"]["START"]["invalid_date_count"], 1)
            self.assertEqual(report["clinical_findings"]["metformin"]["total_metformin_rows"], 2)
            self.assertTrue(report["clinical_findings"]["diabetes_conditions"]["target_code_present"])
            self.assertEqual(
                report["clinical_findings"]["observations_and_hba1c"]["codes_with_multiple_units_count"], 2
            )

            json_path, md_path = save_report(report, out_dir)
            json_text = json_path.read_text(encoding="utf-8")
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIsNone(UUID_PATTERN.search(json_text))
            self.assertIsNone(UUID_PATTERN.search(md_text))
            self.assertNotIn("Alice", json_text)
            self.assertNotIn("123 Main", md_text)

    def test_profile_datasets_reports_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty_dir = Path(tmp) / "empty"
            empty_dir.mkdir()
            report = profile_datasets(data_dir=empty_dir)
            self.assertEqual(
                set(report["missing_files"]),
                {"patients.csv", "conditions.csv", "medications.csv", "observations.csv"},
            )
            self.assertIn("Missing Datasets", render_markdown_report(report))

    def test_save_report_blocks_uuid_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_report = {
                "metadata": {
                    "generated_at_utc": "2026-01-01T00:00:00+00:00",
                    "engine": "stdlib_streaming",
                    "python_version": "3.11.5",
                    "sqlite_version": "3.42.0",
                    "leak": "11111111-1111-1111-1111-111111111111",
                },
                "missing_files": [],
                "datasets": {},
                "referential_integrity": {},
                "clinical_findings": {},
                "performance": {
                    "total_elapsed_seconds": 0.1,
                    "process_memory_final_mb": {"peak_rss_mb": 10.0},
                },
            }
            with self.assertRaisesRegex(RuntimeError, "Privacy guard triggered"):
                save_report(bad_report, Path(tmp) / "out")


if __name__ == "__main__":
    unittest.main()
