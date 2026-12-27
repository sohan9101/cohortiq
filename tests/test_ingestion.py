"""Unit tests for CSV validation and streaming ingestion."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cohortiq.etl.audit import AuditRecorder
from cohortiq.etl.ingestion import ingest_conditions, ingest_observations, ingest_patients
from cohortiq.etl.normalization import ObservationNormalizer
from cohortiq.etl.privacy import Pseudonymizer
from cohortiq.etl.validation import SchemaValidationError, parse_calendar_date
from cohortiq.warehouse.database import open_build_connection

P1 = "11111111-1111-1111-1111-111111111111"
P_UNKNOWN = "99999999-9999-9999-9999-999999999999"


class TestIngestionAndValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.data_dir = self.tmp_path / "raw"
        self.data_dir.mkdir()
        self.db_path = self.tmp_path / "test.db"
        self.conn = open_build_connection(self.db_path)
        self.conn.execute(
            "INSERT INTO pipeline_runs (run_id, schema_version, started_at_utc, status, data_dir_label, pseudonym_key_source) "
            "VALUES ('r1', '1.0.0', '2026-01-01T00:00:00+00:00', 'running', 'raw', 'test');"
        )
        self.pseudo = Pseudonymizer(b"0123456789abcdef0123456789abcdef", source_label="test")
        self.audit = AuditRecorder(self.conn, "r1")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_timestamp_calendar_date_preservation(self) -> None:
        # Late evening UTC timestamp must NOT shift to the next day on IST (+05:30).
        self.assertEqual(parse_calendar_date("2021-03-10T23:45:00Z"), ("2021-03-10", None))
        self.assertEqual(parse_calendar_date("2021-03-10T18:35:00Z"), ("2021-03-10", None))
        self.assertEqual(parse_calendar_date("2021-03-10T23:59:59+05:30"), ("2021-03-10", None))
        self.assertEqual(parse_calendar_date("2020-02-29"), ("2020-02-29", None))

    def test_invalid_calendar_dates_rejected(self) -> None:
        for bad in ("2021-02-29", "2020-02-30", "2020-13-01", "2020-05-10T25:00:00Z", "not-a-date"):
            parsed, err = parse_calendar_date(bad)
            self.assertIsNone(parsed, msg=f"Expected None for {bad}")
            self.assertIsNotNone(err, msg=f"Expected error for {bad}")

    def test_missing_csv_file_raises(self) -> None:
        with self.assertRaises(SchemaValidationError):
            ingest_patients(
                conn=self.conn,
                data_dir=self.data_dir,
                run_id="r1",
                pseudonymizer=self.pseudo,
                audit=self.audit,
            )

    def test_missing_required_header_raises(self) -> None:
        (self.data_dir / "patients.csv").write_text("Id,BIRTHDATE\n", encoding="utf-8")
        with self.assertRaises(SchemaValidationError) as ctx:
            ingest_patients(
                conn=self.conn,
                data_dir=self.data_dir,
                run_id="r1",
                pseudonymizer=self.pseudo,
                audit=self.audit,
            )
        self.assertIn("missing required headers", str(ctx.exception))

    def test_unknown_patient_and_missing_optional_fields(self) -> None:
        (self.data_dir / "patients.csv").write_text(
            "Id,BIRTHDATE,DEATHDATE,GENDER,RACE,ETHNICITY,MARITAL\n"
            f"{P1},1975-05-20,,M,white,nonhispanic,\n",
            encoding="utf-8",
        )
        valid_keys, _ = ingest_patients(
            conn=self.conn,
            data_dir=self.data_dir,
            run_id="r1",
            pseudonymizer=self.pseudo,
            audit=self.audit,
        )
        self.assertEqual(len(valid_keys), 1)
        self.assertEqual(self.audit.tables["patients"].missing_optional_counts["DEATHDATE"], 1)
        self.assertEqual(self.audit.tables["patients"].missing_optional_counts["MARITAL"], 1)

        (self.data_dir / "conditions.csv").write_text(
            "START,STOP,PATIENT,CODE,DESCRIPTION\n"
            f"2020-01-01,,{P1},44054006,Diabetes\n"
            f"2020-01-02,,{P_UNKNOWN},44054006,Diabetes\n"
            f"2020-02-30,,{P1},15777000,Prediabetes\n",
            encoding="utf-8",
        )
        ingest_conditions(
            conn=self.conn,
            data_dir=self.data_dir,
            run_id="r1",
            pseudonymizer=self.pseudo,
            valid_patient_keys=valid_keys,
            audit=self.audit,
        )
        rec = self.audit.tables["conditions"]
        self.assertEqual(rec.source_rows, 3)
        self.assertEqual(rec.accepted_rows, 1)
        self.assertEqual(rec.rejected_rows, 2)
        self.assertEqual(rec.missing_optional_counts["STOP"], 1)
        self.assertEqual(
            rec.reason_counts[("rejected", "UNKNOWN_PATIENT_REFERENCE")], 1
        )
        self.assertEqual(
            rec.reason_counts[("rejected", "START_INVALID_CALENDAR_DATE")], 1
        )

    def test_valid_ingestion_and_malformed_row(self) -> None:
        (self.data_dir / "patients.csv").write_text(
            "Id,BIRTHDATE,DEATHDATE,GENDER,RACE,ETHNICITY,MARITAL\n"
            f"{P1},1975-05-20,,F,asian,nonhispanic,M\n",
            encoding="utf-8",
        )
        valid_keys, _ = ingest_patients(
            conn=self.conn,
            data_dir=self.data_dir,
            run_id="r1",
            pseudonymizer=self.pseudo,
            audit=self.audit,
        )
        (self.data_dir / "observations.csv").write_text(
            "DATE,PATIENT,CODE,DESCRIPTION,VALUE,UNITS,TYPE\n"
            f"2021-05-01T10:00:00Z,{P1},4548-4,HbA1c,6.1,%,numeric\n"
            f"2021-05-02T10:00:00Z,{P1},BAD_ROW\n",
            encoding="utf-8",
        )
        obs_norm = ObservationNormalizer()
        ingest_observations(
            conn=self.conn,
            data_dir=self.data_dir,
            run_id="r1",
            pseudonymizer=self.pseudo,
            valid_patient_keys=valid_keys,
            normalizer=obs_norm,
            audit=self.audit,
        )
        rec = self.audit.tables["observations"]
        self.assertEqual(rec.accepted_rows, 1)
        self.assertEqual(rec.rejected_rows, 1)
        self.assertEqual(rec.reason_counts[("rejected", "MALFORMED_ROW_COLUMN_COUNT")], 1)


if __name__ == "__main__":
    unittest.main()
