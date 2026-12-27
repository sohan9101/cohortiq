"""Boundary-condition and independent-verification tests for the CohortIQ research engine."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from cohortiq.etl.pipeline import run_etl_pipeline
from cohortiq.etl.privacy import Pseudonymizer
from cohortiq.research.cohort import (
    _fetch_eligible_patient_keys_internal,
    execute_cohort_query,
)
from cohortiq.research.independent_verify import verify_mandatory_question
from cohortiq.research.presets import get_preset
from cohortiq.warehouse.database import open_readonly_connection


def _build_boundary_fixture(raw_dir: Path) -> None:
    """Create synthetic patients testing every mandatory research-question boundary."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    # Use non-UUID IDs too to exercise Phase 1 privacy regression across arbitrary IDs.
    patients = [
        ("PT-EXACT-18", "2000-03-10"),       # Starts metformin 2018-03-10 (exact 18) -> INCLUDE
        ("PT-ONE-DAY-YOUNG", "2000-03-11"),  # Starts metformin 2018-03-10 (17y364d) -> EXCLUDE
        ("PT-EARLY-THEN-LATE", "2000-01-01"),# Med at 2017-12-31 (17) AND 2019-01-01 (19) -> EXCLUDE
        ("PT-LEAP-FEB28", "2000-02-29"),     # Starts metformin 2018-02-28 (17 under Mar 1 rule) -> EXCLUDE
        ("PT-LEAP-MAR01", "2000-02-29"),     # Starts metformin 2018-03-01 (18 under Mar 1 rule) -> INCLUDE
        ("PT-HBA1C-EQ-57", "1980-01-01"),    # HbA1c == 5.7 exactly -> EXCLUDE
        ("PT-HBA1C-GT-57", "1980-01-01"),    # HbA1c == 5.8 -> INCLUDE
        ("PT-SAME-DAY-LAB", "1980-01-01"),   # HbA1c on same calendar day -> EXCLUDE
        ("PT-NEXT-DAY-LAB", "1980-01-01"),   # HbA1c on strictly next day -> INCLUDE
        ("PT-BEFORE-ONLY", "1980-01-01"),    # HbA1c strictly before first med only -> EXCLUDE (after) / INCLUDE (before)
        ("PT-DIAG-AFTER-MED", "1980-01-01"), # T2D diagnosed after metformin start -> INCLUDE
        ("PT-NO-DIAG", "1980-01-01"),        # No 44054006 diagnosis -> EXCLUDE
        ("PT-NO-MET", "1980-01-01"),         # No metformin prescription -> EXCLUDE
        ("PT-MULTI-LAB-DUP", "1980-01-01"),  # Multiple qualifying + exact dup HbA1c -> COUNTED ONCE
        ("PT-BAD-UNIT", "1980-01-01"),       # Only mmol/mol HbA1c -> EXCLUDE (quarantined)
        ("PT-COMBO-MET", "1980-01-01"),      # Sitagliptin/Metformin combo -> INCLUDE
    ]
    p_lines = ["Id,BIRTHDATE,DEATHDATE,FIRST,LAST,ADDRESS,GENDER,RACE,ETHNICITY,MARITAL"]
    for pid, bd in patients:
        p_lines.append(f"{pid},{bd},,AliceSecret,HiddenLast,999 Private Ave,F,white,nonhispanic,M")
    (raw_dir / "patients.csv").write_text("\n".join(p_lines) + "\n", encoding="utf-8")

    c_lines = ["START,STOP,PATIENT,CODE,DESCRIPTION"]
    for pid, _ in patients:
        if pid == "PT-NO-DIAG":
            c_lines.append(f"2018-01-01,,{pid},15777000,Prediabetes")
        elif pid == "PT-DIAG-AFTER-MED":
            c_lines.append(f"2021-01-01,,{pid},44054006,Diabetes")
        else:
            c_lines.append(f"2015-01-01,,{pid},44054006,Diabetes")
    (raw_dir / "conditions.csv").write_text("\n".join(c_lines) + "\n", encoding="utf-8")

    m_lines = ["START,STOP,PATIENT,CODE,DESCRIPTION"]
    m_rows = [
        ("2018-03-10T22:00:00Z", "", "PT-EXACT-18", "860975", "24 HR Metformin 500 MG"),
        ("2018-03-10T22:00:00Z", "", "PT-ONE-DAY-YOUNG", "860975", "24 HR Metformin 500 MG"),
        ("2017-12-31T23:00:00Z", "", "PT-EARLY-THEN-LATE", "860975", "24 HR Metformin 500 MG"),
        ("2019-01-01T10:00:00Z", "", "PT-EARLY-THEN-LATE", "860975", "24 HR Metformin 500 MG"),
        ("2018-02-28T23:30:00Z", "", "PT-LEAP-FEB28", "860975", "24 HR Metformin 500 MG"),
        ("2018-03-01T00:01:00Z", "", "PT-LEAP-MAR01", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-HBA1C-EQ-57", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-HBA1C-GT-57", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T23:00:00Z", "", "PT-SAME-DAY-LAB", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T23:00:00Z", "", "PT-NEXT-DAY-LAB", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-BEFORE-ONLY", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-DIAG-AFTER-MED", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-NO-DIAG", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-NO-MET", "314076", "lisinopril 10 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-MULTI-LAB-DUP", "860975", "24 HR Metformin 500 MG"),
        ("2018-06-01T10:00:00Z", "", "PT-MULTI-LAB-DUP", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-BAD-UNIT", "860975", "24 HR Metformin 500 MG"),
        ("2018-05-01T10:00:00Z", "", "PT-COMBO-MET", "999991", "Sitagliptin 50 MG / Metformin 500 MG Oral Tablet"),
    ]
    for st, sp, pid, code, desc in m_rows:
        m_lines.append(f"{st},{sp},{pid},{code},{desc}")
    (raw_dir / "medications.csv").write_text("\n".join(m_lines) + "\n", encoding="utf-8")

    o_lines = ["DATE,PATIENT,CODE,DESCRIPTION,VALUE,UNITS,TYPE"]
    o_rows = [
        ("2018-04-01T10:00:00Z", "PT-EXACT-18", "4548-4", "HbA1c", "6.0", "%", "numeric"),
        ("2018-03-11T00:05:00Z", "PT-ONE-DAY-YOUNG", "4548-4", "HbA1c", "6.0", "%", "numeric"),
        ("2019-06-01T10:00:00Z", "PT-EARLY-THEN-LATE", "4548-4", "HbA1c", "7.0", "%", "numeric"),
        ("2018-03-02T10:00:00Z", "PT-LEAP-FEB28", "4548-4", "HbA1c", "6.1", "%", "numeric"),
        ("2018-03-02T10:00:00Z", "PT-LEAP-MAR01", "4548-4", "HbA1c", "6.1", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-HBA1C-EQ-57", "4548-4", "HbA1c", "5.7", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-HBA1C-GT-57", "4548-4", "HbA1c", "5.8", "%", "numeric"),
        ("2018-05-01T23:59:00Z", "PT-SAME-DAY-LAB", "4548-4", "HbA1c", "6.5", "%", "numeric"),
        ("2018-05-02T00:01:00Z", "PT-NEXT-DAY-LAB", "4548-4", "HbA1c", "6.5", "%", "numeric"),
        ("2018-04-30T10:00:00Z", "PT-BEFORE-ONLY", "4548-4", "HbA1c", "6.5", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-DIAG-AFTER-MED", "4548-4", "HbA1c", "6.2", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-NO-DIAG", "4548-4", "HbA1c", "6.8", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-NO-MET", "4548-4", "HbA1c", "6.8", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-MULTI-LAB-DUP", "4548-4", "HbA1c", "6.4", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-MULTI-LAB-DUP", "4548-4", "HbA1c", "6.4", "%", "numeric"),
        ("2018-07-01T10:00:00Z", "PT-MULTI-LAB-DUP", "4548-4", "HbA1c", "7.1", "%", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-BAD-UNIT", "4548-4", "HbA1c", "45", "mmol/mol", "numeric"),
        ("2018-06-01T10:00:00Z", "PT-COMBO-MET", "4548-4", "HbA1c", "6.3", "%", "numeric"),
    ]
    for dt, pid, code, desc, val, unit, typ in o_rows:
        o_lines.append(f"{dt},{pid},{code},{desc},{val},{unit},{typ}")
    (raw_dir / "observations.csv").write_text("\n".join(o_lines) + "\n", encoding="utf-8")


class TestResearchEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raw_dir = self.root / "raw"
        self.db_path = self.root / "processed" / "cohortiq.db"
        self.key_path = self.root / "secrets" / "hmac.key"
        _build_boundary_fixture(self.raw_dir)
        run_etl_pipeline(
            data_dir=self.raw_dir,
            db_path=self.db_path,
            key_path=self.key_path,
        )
        self.pseudo = Pseudonymizer.from_env_or_file(key_path=self.key_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_mandatory_boundary_conditions_exact_internal_set(self) -> None:
        spec = get_preset("mandatory")
        eligible_keys = _fetch_eligible_patient_keys_internal(self.db_path, spec)
        expected_ids = {
            "PT-EXACT-18",
            "PT-LEAP-MAR01",
            "PT-HBA1C-GT-57",
            "PT-NEXT-DAY-LAB",
            "PT-DIAG-AFTER-MED",
            "PT-MULTI-LAB-DUP",
            "PT-COMBO-MET",
        }
        expected_keys = {self.pseudo.pseudonymize(pid, domain="patient") for pid in expected_ids}
        self.assertEqual(eligible_keys, expected_keys)
        self.assertEqual(len(eligible_keys), 7)

        # Public researcher interface MUST suppress count=7 (<10) without revealing it.
        public_res = execute_cohort_query(self.db_path, spec)
        self.assertEqual(public_res["status"], "suppressed")
        self.assertIsNone(public_res["count"])
        self.assertNotIn("PT-", str(public_res))
        self.assertNotIn("AliceSecret", str(public_res))

    def test_before_preset_includes_pre_treatment_patient(self) -> None:
        spec = get_preset("adult_metformin_hba1c_before")
        keys = _fetch_eligible_patient_keys_internal(self.db_path, spec)
        self.assertEqual(keys, {self.pseudo.pseudonymize("PT-BEFORE-ONLY", domain="patient")})
        self.assertNotIn(self.pseudo.pseudonymize("PT-EXACT-18", domain="patient"), keys)
        self.assertNotIn(self.pseudo.pseudonymize("PT-NEXT-DAY-LAB", domain="patient"), keys)

    def test_independent_verifier_agrees_with_sql(self) -> None:
        res = verify_mandatory_question(
            db_path=self.db_path,
            raw_dir=self.raw_dir,
            key_path=self.key_path,
        )
        self.assertTrue(res["agreement"]["eligible_sets_agree"])
        # Both are suppressed because synthetic fixture has 7 < 10 qualifying patients.
        self.assertEqual(res["primary_sql"]["status"], "suppressed")
        self.assertEqual(res["independent_raw_csv"]["status"], "suppressed")
        self.assertIsNone(res["primary_sql"]["count"])
        self.assertIsNone(res["agreement"]["only_in_primary_count"])

    def test_readonly_warehouse_rejects_writes(self) -> None:
        conn = open_readonly_connection(self.db_path)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM patients;")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
