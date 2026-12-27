"""End-to-end synthetic ETL pipeline tests using Python unittest."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from cohortiq.etl.pipeline import FORBIDDEN_WAREHOUSE_COLUMNS, run_etl_pipeline

P1 = "11111111-1111-1111-1111-111111111111"
P2 = "22222222-2222-2222-2222-222222222222"


def _write_fixture(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "patients.csv").write_text(
        "Id,BIRTHDATE,DEATHDATE,SSN,DRIVERS,PASSPORT,PREFIX,FIRST,LAST,ADDRESS,CITY,COUNTY,ZIP,LAT,LON,GENDER,RACE,ETHNICITY,MARITAL\n"
        f"{P1},1970-01-15,,999-00-1111,S123,P123,Mr.,Alice,Secret,123 Main,Boston,Suffolk,02138,42.3,-71.1,F,white,nonhispanic,M\n"
        f"{P2},1985-06-20,,999-00-2222,S456,P456,Ms.,Bob,Hidden,456 Oak,Cambridge,Middlesex,02139,42.4,-71.2,M,asian,hispanic,\n",
        encoding="utf-8",
    )
    (data_dir / "conditions.csv").write_text(
        "START,STOP,PATIENT,ENCOUNTER,CODE,DESCRIPTION\n"
        f"2019-01-01,,{P1},enc-1,44054006,Diabetes\n"
        f"2020-02-01,2020-02-10,{P2},enc-2,15777000,Prediabetes\n",
        encoding="utf-8",
    )
    (data_dir / "medications.csv").write_text(
        "START,STOP,PATIENT,PAYER,ENCOUNTER,CODE,DESCRIPTION,DISPENSES,REASONCODE,REASONDESCRIPTION\n"
        # Late UTC timestamp preserved as 2020-05-10; STOP before START corrected to NULL while START kept.
        f"2020-05-10T22:30:00Z,2020-05-09T10:00:00Z,{P1},pay-1,enc-1,860975,24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet,1,44054006,Diabetes\n"
        f"2020-06-01T09:00:00Z,,{P2},pay-1,enc-2,314076,lisinopril 10 MG Oral Tablet,2,,\n",
        encoding="utf-8",
    )
    (data_dir / "observations.csv").write_text(
        "DATE,PATIENT,ENCOUNTER,CODE,DESCRIPTION,VALUE,UNITS,TYPE\n"
        # Exact duplicate pair -> 1 kept, 1 removed
        f"2020-05-11T23:00:00Z,{P1},enc-1,4548-4,Hemoglobin A1c/Hemoglobin.total in Blood,5.8,%,numeric\n"
        f"2020-05-11T23:00:00Z,{P1},enc-1,4548-4,Hemoglobin A1c/Hemoglobin.total in Blood,5.8,%,numeric\n"
        # Legitimate repeated lab same patient/date/code with different value -> MUST be kept!
        f"2020-05-11T23:00:00Z,{P1},enc-1,4548-4,Hemoglobin A1c/Hemoglobin.total in Blood,6.2,%,numeric\n"
        # Globulin g/dL -> g/L * 10
        f"2020-05-12T10:00:00Z,{P1},enc-1,10834-0,Globulin,2.5,g/dL,numeric\n"
        # eGFR incompatible mL/min -> quarantined
        f"2020-05-12T10:00:00Z,{P1},enc-1,33914-3,eGFR,80,mL/min,numeric\n"
        # Low HbA1c 2.3 preserved
        f"2020-05-13T10:00:00Z,{P2},enc-2,4548-4,Hemoglobin A1c/Hemoglobin.total in Blood,2.3,%,numeric\n",
        encoding="utf-8",
    )


class TestPipelineEndToEnd(unittest.TestCase):
    def test_end_to_end_reconciliation_privacy_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "raw"
            db_path = root / "processed" / "cohortiq.db"
            reports_dir = root / "reports"
            key_path = root / "secrets" / "hmac.key"
            _write_fixture(data_dir)

            summary1 = run_etl_pipeline(
                data_dir=data_dir,
                db_path=db_path,
                reports_dir=reports_dir,
                key_path=key_path,
            )
            self.assertTrue(summary1["all_reconciled"])
            self.assertEqual(summary1["integrity"]["foreign_key_violations"], 0)
            self.assertEqual(summary1["integrity"]["integrity_check"], "ok")
            self.assertEqual(summary1["privacy"]["direct_identifier_columns_present"], [])
            self.assertEqual(summary1["privacy"]["raw_patient_uuids_found_in_warehouse"], 0)

            obs_t = summary1["tables"]["observations"]
            self.assertEqual(obs_t["source_rows"], 6)
            self.assertEqual(obs_t["duplicate_rows_removed"], 1)
            self.assertEqual(obs_t["rejected_rows"], 1)  # incompatible eGFR
            self.assertEqual(obs_t["accepted_rows"], 4)  # 5.8 + 6.2 + Globulin + 2.3

            med_t = summary1["tables"]["medications"]
            self.assertEqual(med_t["corrected_rows"], 1)  # STOP < START

            conn = sqlite3.connect(str(db_path))
            try:
                # Verify no forbidden direct-identifier columns exist anywhere.
                for tbl in ("patients", "conditions", "medications", "observations"):
                    cols = {r[1].upper() for r in conn.execute(f"PRAGMA table_info({tbl});").fetchall()}
                    self.assertFalse(cols & FORBIDDEN_WAREHOUSE_COLUMNS)

                # Verify raw patient IDs are nowhere in patients, conditions, medications, observations.
                p_keys1 = sorted(r[0] for r in conn.execute("SELECT patient_key FROM patients;").fetchall())
                self.assertNotIn(P1, p_keys1)
                self.assertNotIn(P2, p_keys1)

                # Verify medication STOP < START preserved START (literal UTC calendar date 2020-05-10) with stop_date=NULL.
                met_row = conn.execute(
                    "SELECT start_date, stop_date, was_stop_corrected, generic_name, is_metformin FROM medications WHERE is_metformin = 1;"
                ).fetchone()
                self.assertEqual(met_row, ("2020-05-10", None, 1, "metformin", 1))

                # Verify Globulin conversion and low HbA1c preservation.
                glob_row = conn.execute(
                    "SELECT value_numeric, unit_standardized, was_unit_converted FROM observations WHERE code = '10834-0';"
                ).fetchone()
                self.assertEqual(glob_row, (25.0, "g/L", 1))

                hba1c_vals = sorted(
                    r[0] for r in conn.execute("SELECT value_numeric FROM observations WHERE code = '4548-4';").fetchall()
                )
                self.assertEqual(hba1c_vals, [2.3, 5.8, 6.2])
            finally:
                conn.close()

            # Re-run pipeline: must be deterministic with identical counts & stable pseudonyms.
            summary2 = run_etl_pipeline(
                data_dir=data_dir,
                db_path=db_path,
                reports_dir=reports_dir,
                key_path=key_path,
            )
            self.assertEqual(summary1["totals"], summary2["totals"])
            conn2 = sqlite3.connect(str(db_path))
            try:
                p_keys2 = sorted(r[0] for r in conn2.execute("SELECT patient_key FROM patients;").fetchall())
                self.assertEqual(p_keys1, p_keys2)
            finally:
                conn2.close()


if __name__ == "__main__":
    unittest.main()
