"""Automated tests for CohortIQ Phase 5.3 Research Methodology Advisor."""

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
from cohortiq.research.methodology import (
    ADVISOR_DISCLAIMER,
    ADVISOR_MODE,
    generate_methodology_from_dict,
    generate_methodology_guidance,
)
from cohortiq.research.models import CohortQuerySpec, QueryValidationError
from cohortiq.research.presets import get_preset
from cohortiq.research.privacy_guard import SUPPRESSED_MESSAGE
from cohortiq.resilience.fixtures import build_alternative_dataset_fixture


EXPECTED_TOP_KEYS = {
    "status",
    "advisor_mode",
    "disclaimer",
    "research_question_summary",
    "research_design",
    "population_definition",
    "clinical_criteria",
    "temporal_definition",
    "counting_methodology",
    "interpretation_guidance",
    "methodological_limitations",
    "suggested_future_research",
    "privacy_considerations",
    "applied_rule_ids",
}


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


class TestMethodologyAdvisor(unittest.TestCase):
    """Pure unit tests — zero SQLite or filesystem access."""

    def test_mandatory_query_methodology_complete_and_deterministic(self) -> None:
        spec = get_preset("mandatory")
        m1 = generate_methodology_guidance(spec)
        m2 = generate_methodology_guidance(spec)

        self.assertEqual(json.dumps(m1, sort_keys=True), json.dumps(m2, sort_keys=True))
        self.assertEqual(set(m1.keys()), EXPECTED_TOP_KEYS)
        self.assertEqual(m1["status"], "ok")
        self.assertEqual(m1["advisor_mode"], ADVISOR_MODE)
        self.assertEqual(m1["disclaimer"], ADVISOR_DISCLAIMER)
        self.assertEqual(m1["research_design"]["rule_id"], "DESIGN_TEMP_ANCHORED_COHORT")
        self.assertEqual(m1["temporal_definition"]["rule_id"], "TEMP_STRICT_AFTER")
        self.assertIn("same-day", m1["temporal_definition"]["detail"].lower())

        rule_ids = set(m1["applied_rule_ids"])
        for expected in (
            "DIAG_INCLUSION",
            "DIAG_VS_CONFIRMED_DISEASE",
            "DIAG_TIMING_UNCONSTRAINED",
            "MED_EXPOSURE_DEFINITION",
            "MED_NOT_ADHERENCE",
            "AGE_AT_MED_START",
            "LAB_CRITERION_DEFINITION",
            "LAB_NOT_LATEST_VALUE",
            "LAB_NOT_DIAGNOSIS",
            "LAB_NO_BASELINE_CHANGE",
            "TEMP_STRICT_AFTER",
            "TEMP_NO_FIXED_WINDOW",
            "COUNT_DISTINCT_PATIENTS",
            "LIM_OBSERVATIONAL_DESIGN",
            "LIM_NO_CAUSAL_INFERENCE",
            "FUTURE_BASELINE_FOLLOWUP",
            "FUTURE_FOLLOWUP_WINDOW",
            "FUTURE_COMPARATOR_COHORT",
            "FUTURE_ADHERENCE_ANALYSIS",
            "PRIV_MINIMUM_COHORT_THRESHOLD",
        ):
            self.assertIn(expected, rule_ids)

        # Ensure metformin combination-product and March 1 leap-day policy are documented.
        serialized = json.dumps(m1)
        self.assertIn("is_metformin = 1", serialized)
        self.assertIn("combination", serialized.lower())
        self.assertIn("March 1", serialized)
        self.assertNotIn("66", serialized)

        # Every future research suggestion is explicitly non-executable.
        for fr in m1["suggested_future_research"]:
            self.assertFalse(fr["executable"])
            self.assertIn("not currently executable", fr["status_label"].lower())

    def test_diagnosis_medication_and_lab_only_conditional_rules(self) -> None:
        # Diagnosis-only
        diag = generate_methodology_guidance(CohortQuerySpec(diagnosis_code="44054006"))
        diag_rules = set(diag["applied_rule_ids"])
        self.assertEqual(diag["research_design"]["rule_id"], "DESIGN_DESCRIPTIVE_COHORT")
        self.assertEqual(diag["temporal_definition"]["rule_id"], "TEMP_NOT_APPLICABLE")
        self.assertIn("DIAG_INCLUSION", diag_rules)
        self.assertNotIn("MED_EXPOSURE_DEFINITION", diag_rules)
        self.assertNotIn("LAB_CRITERION_DEFINITION", diag_rules)
        self.assertNotIn("AGE_AT_MED_START", diag_rules)
        self.assertNotIn("DIAG_TIMING_UNCONSTRAINED", diag_rules)

        # Medication-only
        med = generate_methodology_guidance(CohortQuerySpec(medication_ingredient="metformin"))
        med_rules = set(med["applied_rule_ids"])
        self.assertIn("MED_EXPOSURE_DEFINITION", med_rules)
        self.assertIn("MED_NOT_ADHERENCE", med_rules)
        self.assertNotIn("DIAG_INCLUSION", med_rules)
        self.assertNotIn("LAB_CRITERION_DEFINITION", med_rules)
        self.assertNotIn("AGE_AT_MED_START", med_rules)

        # Lab-only
        lab = generate_methodology_guidance(
            CohortQuerySpec(lab_code="4548-4", lab_unit="%", lab_operator=">", lab_threshold=6.5)
        )
        lab_rules = set(lab["applied_rule_ids"])
        self.assertIn("LAB_CRITERION_DEFINITION", lab_rules)
        self.assertIn("LAB_NOT_LATEST_VALUE", lab_rules)
        self.assertIn("LAB_NO_BASELINE_CHANGE", lab_rules)
        self.assertNotIn("DIAG_INCLUSION", lab_rules)
        self.assertNotIn("MED_EXPOSURE_DEFINITION", lab_rules)
        self.assertNotIn("FUTURE_ADHERENCE_ANALYSIS", lab_rules)

    def test_before_after_and_any_temporal_semantics_and_age_range(self) -> None:
        before_m = generate_methodology_guidance(get_preset("adult_metformin_hba1c_before"))
        self.assertEqual(before_m["temporal_definition"]["rule_id"], "TEMP_STRICT_BEFORE")
        self.assertIn("TEMP_NO_FIXED_WINDOW_BEFORE", before_m["applied_rule_ids"])

        any_m = generate_methodology_guidance(
            CohortQuerySpec(
                medication_ingredient="metformin",
                min_age_at_med_start=18,
                max_age_at_med_start=65,
                lab_code="4548-4",
                lab_unit="%",
                lab_operator=">=",
                lab_threshold=6.0,
                temporal_relation="any",
            )
        )
        self.assertEqual(any_m["temporal_definition"]["rule_id"], "TEMP_UNCONSTRAINED_DATE")
        self.assertEqual(any_m["research_design"]["rule_id"], "DESIGN_DESCRIPTIVE_COHORT")
        self.assertIn("18–65", any_m["clinical_criteria"][1]["title"])

    def test_custom_codes_never_echoed_and_invalid_inputs_rejected(self) -> None:
        res = generate_methodology_from_dict(
            {
                "diagnosis_code": "ECHO_CUSTOM_DIAG_999",
                "medication_ingredient": "echo_custom_ing",
                "lab_code": "ECHO_LAB_777",
                "lab_unit": "echo_unit",
                "lab_operator": ">",
                "lab_threshold": 5.0,
            }
        )
        raw_out = json.dumps(res)
        for token in ("ECHO_CUSTOM_DIAG_999", "echo_custom_ing", "ECHO_LAB_777", "echo_unit"):
            self.assertNotIn(token, raw_out)

        bad_inputs = [
            {"diagnosis_code": "44054006", "name": "ECHO_NAME"},
            {"diagnosis_code": "44054006", "description": "ECHO_DESC"},
            {"diagnosis_code": "44054006", "patient_id": "PT-SECRET"},
            {"diagnosis_code": "44054006", "count": 5},
            {"question": "How many patients have T2D?"},
            {"sql": "SELECT * FROM patients"},
            {"min_age_at_med_start": 18},
            {},
        ]
        for bad in bad_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(QueryValidationError):
                    generate_methodology_from_dict(bad)


class TestMethodologyAPI(unittest.TestCase):
    """HTTP integration tests for POST /api/research/methodology."""

    def test_endpoint_zero_db_access_security_and_no_echo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            srv = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=root / "nonexistent.db",
                reports_dir=root / "reports",
            )
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                mandatory_body = {
                    "diagnosis_code": "44054006",
                    "medication_ingredient": "metformin",
                    "min_age_at_med_start": 18,
                    "lab_code": "4548-4",
                    "lab_unit": "%",
                    "lab_operator": ">",
                    "lab_threshold": 5.7,
                    "temporal_relation": "after",
                }
                st, body, hdrs = _http_json(base, "POST", "/api/research/methodology", mandatory_body)
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertEqual(set(body.keys()), EXPECTED_TOP_KEYS)
                self.assertNotIn("count", body)
                self.assertNotIn("elapsed_ms", body)

                # Reject unknown/free-text/patient-targeting inputs without echo.
                for bad in (
                    {"diagnosis_code": "44054006", "patient_id": "ECHO_PT_ID"},
                    {"diagnosis_code": "44054006", "name": "ECHO_NAME_FIELD"},
                    {"diagnosis_code": "44054006", "extra": "ECHO_EXTRA"},
                    {"question": "ECHO_QUESTION"},
                    {"lab_code": "4548-4", "lab_operator": "LIKE", "lab_threshold": 5.7},
                ):
                    bst, bbody, _ = _http_json(base, "POST", "/api/research/methodology", bad)
                    self.assertEqual(bst, 400)
                    raw_bad = json.dumps(bbody)
                    for tok in ("ECHO_PT_ID", "ECHO_NAME_FIELD", "ECHO_EXTRA", "ECHO_QUESTION", "LIKE"):
                        self.assertNotIn(tok, raw_bad)

                # Cross-origin blocked.
                ost, _, _ = _http_json(
                    base,
                    "POST",
                    "/api/research/methodology",
                    {"diagnosis_code": "44054006"},
                    headers={"Origin": "http://evil.example:8000"},
                )
                self.assertEqual(ost, 403)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)

    def test_methodology_independent_of_cohort_size_and_preserves_suppression(self) -> None:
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

            srv_no_db = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=root / "missing.db",
                reports_dir=root / "reports",
            )
            srv_with_db = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=db_path,
                reports_dir=root / "reports",
            )
            base_no = f"http://127.0.0.1:{srv_no_db.server_address[1]}"
            base_with = f"http://127.0.0.1:{srv_with_db.server_address[1]}"
            t1 = threading.Thread(target=srv_no_db.serve_forever, daemon=True)
            t2 = threading.Thread(target=srv_with_db.serve_forever, daemon=True)
            t1.start()
            t2.start()
            try:
                # Prediabetes has 9 patients (suppressed) in alt.db, 0 in missing.db.
                q = {"diagnosis_code": "15777000"}
                s1, m1, _ = _http_json(base_no, "POST", "/api/research/methodology", q)
                s2, m2, _ = _http_json(base_with, "POST", "/api/research/methodology", q)
                self.assertEqual(s1, 200)
                self.assertEqual(s2, 200)
                self.assertEqual(m1, m2)

                # Execution remains canonically suppressed (exact 3 keys).
                sq, rq, _ = _http_json(base_with, "POST", "/api/research/query", q)
                self.assertEqual(sq, 200)
                self.assertEqual(
                    rq,
                    {"status": "suppressed", "count": None, "message": SUPPRESSED_MESSAGE},
                )
            finally:
                srv_no_db.shutdown()
                srv_no_db.server_close()
                srv_with_db.shutdown()
                srv_with_db.server_close()
                t1.join(timeout=3)
                t2.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
