"""Automated tests for CohortIQ Phase 5.2 Intelligent Research Studio.

Interpreter tests run completely isolated from any database.
API integration tests verify zero DB access during interpretation, strict envelopes,
security headers, no raw input echo, and preserved k >= 10 suppression on execution.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cohortiq.api.server import CohortIQHTTPServer
from cohortiq.etl.pipeline import run_etl_pipeline
from cohortiq.research.interpreter import (
    INTERPRETER_MODE,
    MAX_QUESTION_LENGTH,
    interpret_question,
    list_suggested_questions,
)
from cohortiq.research.models import CohortQuerySpec
from cohortiq.research.presets import get_preset
from cohortiq.research.privacy_guard import SUPPRESSED_MESSAGE
from cohortiq.resilience.fixtures import build_alternative_dataset_fixture


def _http_json(
    base_url: str,
    method: str,
    path: str,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if body is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = "application/json"
    req = Request(f"{base_url}{path}", data=data, headers=hdrs, method=method)
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers.items())
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8")), dict(err.headers.items())


EXPECTED_KEYS = {
    "status",
    "interpreter_mode",
    "code",
    "message",
    "guidance",
    "query",
    "criteria",
    "explanation",
}


class TestDeterministicInterpreter(unittest.TestCase):
    """Pure unit tests — zero SQLite or filesystem access."""

    def test_all_four_suggested_preset_intents_and_mandatory_equivalence(self) -> None:
        examples = {item["id"]: item["question"] for item in list_suggested_questions()}
        self.assertEqual(
            set(examples.keys()),
            {"type2_diabetes", "metformin_patients", "hba1c_gt_6_5", "mandatory"},
        )

        # 1. Type 2 diabetes
        r_t2d = interpret_question(examples["type2_diabetes"])
        self.assertEqual(r_t2d["status"], "ready")
        self.assertEqual(r_t2d["interpreter_mode"], INTERPRETER_MODE)
        self.assertEqual(r_t2d["query"], {"diagnosis_code": "44054006"})
        CohortQuerySpec.from_dict(r_t2d["query"])

        # 2. Metformin
        r_met = interpret_question(examples["metformin_patients"])
        self.assertEqual(r_met["status"], "ready")
        self.assertEqual(r_met["query"], {"medication_ingredient": "metformin"})
        CohortQuerySpec.from_dict(r_met["query"])

        # 3. HbA1c > 6.5%
        r_hba = interpret_question(examples["hba1c_gt_6_5"])
        self.assertEqual(r_hba["status"], "ready")
        self.assertEqual(
            r_hba["query"],
            {
                "lab_code": "4548-4",
                "lab_unit": "%",
                "lab_operator": ">",
                "lab_threshold": 6.5,
            },
        )
        CohortQuerySpec.from_dict(r_hba["query"])

        # 4. Mandatory equivalence with preset
        r_mand = interpret_question(examples["mandatory"])
        self.assertEqual(r_mand["status"], "ready")
        spec_from_interp = CohortQuerySpec.from_dict(r_mand["query"])
        preset_mand = get_preset("mandatory")
        self.assertEqual(spec_from_interp.diagnosis_code, preset_mand.diagnosis_code)
        self.assertEqual(spec_from_interp.medication_ingredient, preset_mand.medication_ingredient)
        self.assertEqual(spec_from_interp.min_age_at_med_start, preset_mand.min_age_at_med_start)
        self.assertEqual(spec_from_interp.max_age_at_med_start, preset_mand.max_age_at_med_start)
        self.assertEqual(spec_from_interp.lab_code, preset_mand.lab_code)
        self.assertEqual(spec_from_interp.lab_unit, preset_mand.lab_unit)
        self.assertEqual(spec_from_interp.lab_operator, preset_mand.lab_operator)
        self.assertEqual(spec_from_interp.lab_threshold, preset_mand.lab_threshold)
        self.assertEqual(spec_from_interp.temporal_relation, preset_mand.temporal_relation)

    def test_casing_synonyms_and_operator_semantics(self) -> None:
        cases = [
            (
                "   HOW MANY   PATIENTS HAVE   T2D?  ",
                {"diagnosis_code": "44054006"},
            ),
            (
                "Count patients with Type II Diabetes Mellitus",
                {"diagnosis_code": "44054006"},
            ),
            (
                "Patients with glycated hemoglobin strictly greater than 5.7 percent",
                {"lab_code": "4548-4", "lab_unit": "%", "lab_operator": ">", "lab_threshold": 5.7},
            ),
            (
                "Patients with A1C >= 6.5%",
                {"lab_code": "4548-4", "lab_unit": "%", "lab_operator": ">=", "lab_threshold": 6.5},
            ),
            (
                "Patients with HbA1c greater than or equal to 6.5 percent",
                {"lab_code": "4548-4", "lab_unit": "%", "lab_operator": ">=", "lab_threshold": 6.5},
            ),
            (
                "Patients with HbA1c <= 7.0%",
                {"lab_code": "4548-4", "lab_unit": "%", "lab_operator": "<=", "lab_threshold": 7.0},
            ),
            (
                "Patients with HbA1c strictly less than 5.7%",
                {"lab_code": "4548-4", "lab_unit": "%", "lab_operator": "<", "lab_threshold": 5.7},
            ),
            (
                "Patients with HbA1c exactly 5.7%",
                {"lab_code": "4548-4", "lab_unit": "%", "lab_operator": "=", "lab_threshold": 5.7},
            ),
            (
                "How many adult metformin patients had HbA1c ≥ 6.5% strictly before their first metformin start date?",
                {
                    "medication_ingredient": "metformin",
                    "min_age_at_med_start": 18,
                    "lab_code": "4548-4",
                    "lab_unit": "%",
                    "lab_operator": ">=",
                    "lab_threshold": 6.5,
                    "temporal_relation": "before",
                },
            ),
            (
                "How many patients with T2D aged 18 or older when they started metformin had at least one A1c above 5.7% on a strictly later calendar day than their first metformin date?",
                {
                    "diagnosis_code": "44054006",
                    "medication_ingredient": "metformin",
                    "min_age_at_med_start": 18,
                    "lab_code": "4548-4",
                    "lab_unit": "%",
                    "lab_operator": ">",
                    "lab_threshold": 5.7,
                    "temporal_relation": "after",
                },
            ),
        ]
        for q, expected_query in cases:
            with self.subTest(question=q):
                res = interpret_question(q)
                self.assertEqual(res["status"], "ready", msg=res)
                self.assertEqual(res["query"], expected_query)
                self.assertEqual(set(res.keys()), EXPECTED_KEYS)
                CohortQuerySpec.from_dict(res["query"])

    def test_ambiguous_and_incomplete_return_needs_clarification(self) -> None:
        cases = [
            ("How many patients have diabetes?", "AMBIGUOUS_DIABETES"),
            ("How many diabetic patients are taking metformin?", "AMBIGUOUS_DIABETES"),
            ("How many patients have HbA1c above 6.5?", "MISSING_HBA1C_UNIT"),
            ("How many patients have HbA1c above %?", "MISSING_THRESHOLD"),
            ("How many patients have HbA1c above", "MISSING_THRESHOLD"),
            ("How many adult patients have type 2 diabetes?", "AGE_REQUIRES_MEDICATION"),
            ("How many patients with type 2 diabetes had HbA1c > 5.7% strictly after?", "TEMPORAL_REQUIRES_MED_AND_LAB"),
            ("Tell me something clinically interesting", "NO_CLINICAL_CRITERIA"),
        ]
        for q, expected_code in cases:
            with self.subTest(question=q):
                res = interpret_question(q)
                self.assertEqual(res["status"], "needs_clarification", msg=res)
                self.assertEqual(res["code"], expected_code)
                self.assertIsNone(res["query"])
                self.assertEqual(res["criteria"], [])
                self.assertIsNone(res["explanation"])

    def test_unsupported_semantics_and_residual_clauses_rejected(self) -> None:
        cases = [
            ("Patients with type 2 diabetes without metformin", "UNSUPPORTED_NEGATION"),
            ("Patients with type 2 diabetes or prediabetes", "UNSUPPORTED_DISJUNCTION"),
            ("Patients with type 2 diabetes and hypertension", "UNSUPPORTED_CLAUSE"),
            ("Female patients with type 2 diabetes in 2022", "UNSUPPORTED_CLAUSE"),
            ("Patients with type 2 diabetes and HbA1c > 5.7% within 6 months of metformin", "UNSUPPORTED_TEMPORAL_WINDOW"),
            ("Patients with HbA1c > 5.7% on the same day as metformin", "UNSUPPORTED_TEMPORAL_WINDOW"),
            ("Patients aged 18 or over at diagnosis with type 2 diabetes", "UNSUPPORTED_AGE_SEMANTICS"),
            ("What is the current age of patients taking metformin?", "UNSUPPORTED_AGE_SEMANTICS"),
            ("Did metformin cause HbA1c to increase?", "UNSUPPORTED_CAUSAL_CLAIM"),
            ("What is the average HbA1c for type 2 diabetes?", "UNSUPPORTED_AGGREGATION"),
            ("Patients with type 1 diabetes", "UNSUPPORTED_DIAGNOSIS"),
            ("Patients with HbA1c above 39 mmol/mol", "UNSUPPORTED_UNIT"),
            ("Patients with eGFR below 60", "UNSUPPORTED_OBSERVATION"),
        ]
        for q, expected_code in cases:
            with self.subTest(question=q):
                res = interpret_question(q)
                self.assertEqual(res["status"], "unsupported", msg=res)
                self.assertEqual(res["code"], expected_code)
                self.assertIsNone(res["query"])

    def test_invalid_inputs_and_no_raw_echo(self) -> None:
        marker_tokens = [
            ("SECRET_PT_ID_998877 patient_id SECRET_PT_ID_998877", "INDIVIDUAL_TARGETING_PROHIBITED", "SECRET_PT_ID_998877"),
            ("List all patients with type 2 diabetes TOKEN_LIST_ECHO", "INDIVIDUAL_TARGETING_PROHIBITED", "TOKEN_LIST_ECHO"),
            ("Export CSV of raw data for ECHO_RAW_EXPORT", "INDIVIDUAL_TARGETING_PROHIBITED", "ECHO_RAW_EXPORT"),
            ("SELECT * FROM patients WHERE id = 'ECHO_SQL_1'", "SQL_NOT_ALLOWED", "ECHO_SQL_1"),
            ("44054006' OR '1'='1 -- ECHO_SQL_2", "SQL_NOT_ALLOWED", "ECHO_SQL_2"),
            ("DROP TABLE observations; ECHO_SQL_3", "SQL_NOT_ALLOWED", "ECHO_SQL_3"),
            ("Patients with HbA1c > NaN%", "NON_FINITE_NUMBER", "NaN"),
            ("Patients with HbA1c > Infinity%", "NON_FINITE_NUMBER", "Infinity"),
            ("Patients with HbA1c > 1e999%", "NON_FINITE_NUMBER", "1e999"),
            ("", "EMPTY_QUESTION", None),
            ("   \n\t  ", "EMPTY_QUESTION", None),
            ("a" * (MAX_QUESTION_LENGTH + 1), "QUESTION_TOO_LONG", "aaaaaaaaaaaa"),
            ("hello\x00ECHO_CTRL", "INVALID_CHARACTERS", "ECHO_CTRL"),
        ]
        for q, expected_code, echo_token in marker_tokens:
            with self.subTest(code=expected_code):
                res = interpret_question(q)
                self.assertEqual(res["status"], "invalid", msg=res)
                self.assertEqual(res["code"], expected_code)
                self.assertIsNone(res["query"])
                if echo_token:
                    self.assertNotIn(echo_token, json.dumps(res))

        # Non-string input
        res_non_str = interpret_question(12345)
        self.assertEqual(res_non_str["status"], "invalid")
        self.assertEqual(res_non_str["code"], "INVALID_QUESTION")


class TestInterpreterAPI(unittest.TestCase):
    """HTTP integration tests for POST /api/research/interpret."""

    def test_interpret_works_without_database_and_enforces_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            srv = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=root / "does_not_exist.db",
                reports_dir=root / "reports",
            )
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # Works with zero DB access.
                st, body, hdrs = _http_json(
                    base,
                    "POST",
                    "/api/research/interpret",
                    {"question": "How many patients have type 2 diabetes?"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertEqual(set(body.keys()), EXPECTED_KEYS)
                self.assertEqual(body["status"], "ready")
                self.assertEqual(body["query"], {"diagnosis_code": "44054006"})

                # Needs clarification -> 200 with no query
                st, body, _ = _http_json(
                    base, "POST", "/api/research/interpret", {"question": "How many patients have diabetes?"}
                )
                self.assertEqual(st, 200)
                self.assertEqual(body["status"], "needs_clarification")
                self.assertIsNone(body["query"])

                # Unsupported -> 200 with no query and no raw input echo
                st, body, _ = _http_json(
                    base,
                    "POST",
                    "/api/research/interpret",
                    {"question": "Patients with type 2 diabetes and ECHO_UNSUP_TOKEN"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(body["status"], "unsupported")
                self.assertIsNone(body["query"])
                self.assertNotIn("ECHO_UNSUP_TOKEN", json.dumps(body))

                # Invalid question content -> 400 with no raw input echo
                st, body, _ = _http_json(
                    base,
                    "POST",
                    "/api/research/interpret",
                    {"question": "SELECT * FROM patients WHERE ssn='ECHO_SECRET_SSN'"},
                )
                self.assertEqual(st, 400)
                self.assertEqual(body["status"], "invalid")
                self.assertIsNone(body["query"])
                self.assertNotIn("ECHO_SECRET_SSN", json.dumps(body))

                # Invalid envelope payloads -> 400 without echo
                bad_envelopes = [
                    {},
                    {"question": "ok", "extra": "ECHO_EXTRA"},
                    {"question": 123},
                    {"q": "How many patients have T2D?"},
                ]
                for payload in bad_envelopes:
                    est, ebody, _ = _http_json(base, "POST", "/api/research/interpret", payload)
                    self.assertEqual(est, 400)
                    self.assertNotIn("ECHO_EXTRA", json.dumps(ebody))

                # Cross-origin blocked
                ost, _, _ = _http_json(
                    base,
                    "POST",
                    "/api/research/interpret",
                    {"question": "How many patients have type 2 diabetes?"},
                    headers={"Origin": "http://evil.example:8000"},
                )
                self.assertEqual(ost, 403)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)

    def test_interpreted_query_preserves_suppression_on_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            db_path = root / "alt.db"
            build_alternative_dataset_fixture(raw_dir)
            run_etl_pipeline(
                data_dir=raw_dir,
                db_path=db_path,
                reports_dir=None,
                key_path=root / "ephemeral.key",
            )

            srv = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=db_path,
                reports_dir=root / "reports",
            )
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # Mandatory question -> 10 (released)
                mand_q = get_preset("mandatory").description
                interp_mand = interpret_question(
                    "How many patients aged 18 or over when they started metformin, with type 2 diabetes, "
                    "had at least one HbA1c above 5.7% after their first metformin date?"
                )
                self.assertEqual(interp_mand["status"], "ready")
                st, exec_m, _ = _http_json(base, "POST", "/api/research/query", interp_mand["query"])
                self.assertEqual(st, 200)
                self.assertEqual(exec_m["status"], "released")
                self.assertEqual(exec_m["count"], 10)
                self.assertTrue(mand_q)

                # Prediabetes in alt dataset has 9 patients -> canonical suppressed response
                interp_pre = interpret_question("How many patients have prediabetes?")
                self.assertEqual(interp_pre["status"], "ready")
                st, exec_p, _ = _http_json(base, "POST", "/api/research/query", interp_pre["query"])
                self.assertEqual(st, 200)
                self.assertEqual(
                    exec_p,
                    {"status": "suppressed", "count": None, "message": SUPPRESSED_MESSAGE},
                )
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
