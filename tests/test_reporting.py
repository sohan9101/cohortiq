"""Automated tests for CohortIQ Phase 5.4 Reproducible Research Reports."""

from __future__ import annotations

import hashlib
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
from cohortiq.research.models import CohortQuerySpec, QueryValidationError
from cohortiq.research.presets import get_preset
from cohortiq.research.privacy_guard import SUPPRESSED_MESSAGE
from cohortiq.research.reporting import (
    REPORT_SCHEMA_VERSION,
    canonicalize_query_spec,
    compute_query_fingerprint,
    generate_research_report,
    is_canonical_mandatory_query,
    validate_report_query_dict,
)
from cohortiq.resilience.fixtures import build_alternative_dataset_fixture


RELEASED_TOP_KEYS = {
    "status",
    "report_metadata",
    "research_objective",
    "cohort_definition",
    "research_finding",
    "methodology",
    "verification",
    "privacy_safeguards",
    "reproducibility",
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
        with urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers.items())
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8")), dict(err.headers.items())


def _write_verification_report(reports_dir: Path, run_id: str, *, agree: bool = True) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "warehouse_run_id": run_id,
        "primary_sql": {"status": "released", "count": 10},
        "independent_raw_csv": {"status": "released", "count": 10},
        "agreement": {"eligible_sets_agree": agree},
    }
    (reports_dir / "research_verification.json").write_text(json.dumps(payload), encoding="utf-8")


class TestReportingUnit(unittest.TestCase):
    def test_canonical_fingerprint_stable_and_sensitive_to_changes(self) -> None:
        q1 = {
            "lab_threshold": 5.7,
            "diagnosis_code": "44054006",
            "medication_ingredient": "metformin",
            "min_age_at_med_start": 18,
            "lab_code": "4548-4",
            "lab_unit": "%",
            "lab_operator": ">",
            "temporal_relation": "after",
        }
        q2 = {
            "temporal_relation": "after",
            "lab_operator": ">",
            "lab_unit": "%",
            "lab_code": "4548-4",
            "min_age_at_med_start": 18,
            "medication_ingredient": "metformin",
            "diagnosis_code": "44054006",
            "lab_threshold": 5.70,
        }
        fp1 = compute_query_fingerprint(canonicalize_query_spec(CohortQuerySpec.from_dict(q1)))
        fp2 = compute_query_fingerprint(canonicalize_query_spec(CohortQuerySpec.from_dict(q2)))
        self.assertEqual(fp1, fp2)
        self.assertTrue(fp1.startswith("qfp_"))
        self.assertTrue(is_canonical_mandatory_query(CohortQuerySpec.from_dict(q1)))

        q3 = dict(q1, lab_operator=">=")
        fp3 = compute_query_fingerprint(canonicalize_query_spec(CohortQuerySpec.from_dict(q3)))
        self.assertNotEqual(fp1, fp3)
        self.assertFalse(is_canonical_mandatory_query(CohortQuerySpec.from_dict(q3)))

    def test_validation_rejects_free_text_counts_questions_and_pii(self) -> None:
        bad_payloads = [
            {"diagnosis_code": "44054006", "count": 66},
            {"diagnosis_code": "44054006", "name": "My report"},
            {"diagnosis_code": "44054006", "description": "Secret text"},
            {"diagnosis_code": "44054006", "patient_id": "PT-1"},
            {"diagnosis_code": "44054006", "extra": "x"},
            {"question": "How many patients have T2D?"},
            {"lab_code": "4548-4", "lab_operator": "LIKE", "lab_threshold": 5.7},
            {},
        ]
        for bad in bad_payloads:
            with self.subTest(bad=bad):
                with self.assertRaises(QueryValidationError):
                    validate_report_query_dict(bad)


class TestReportingSyntheticAndAPI(unittest.TestCase):
    def test_synthetic_released_suppressed_verification_scope_and_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            db_path = root / "alt.db"
            key_path = root / "ephemeral.key"
            reports_dir = root / "reports"
            build_alternative_dataset_fixture(raw_dir)
            summary = run_etl_pipeline(
                data_dir=raw_dir,
                db_path=db_path,
                reports_dir=None,
                key_path=key_path,
            )
            run_id = summary["run_id"]
            db_hash_before = hashlib.sha256(db_path.read_bytes()).hexdigest()
            key_hash_before = hashlib.sha256(key_path.read_bytes()).hexdigest()

            # Start API server against synthetic warehouse.
            srv = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=db_path,
                reports_dir=reports_dir,
            )
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                mandatory_q = {
                    "diagnosis_code": "44054006",
                    "medication_ingredient": "metformin",
                    "min_age_at_med_start": 18,
                    "lab_code": "4548-4",
                    "lab_unit": "%",
                    "lab_operator": ">",
                    "lab_threshold": 5.7,
                    "temporal_relation": "after",
                }

                # 1. Stale/missing verification report is NOT presented as current.
                _write_verification_report(reports_dir, "old_run_id_mismatch", agree=True)
                st_stale, rep_stale, hdrs = _http_json(base, "POST", "/api/research/report", mandatory_q)
                self.assertEqual(st_stale, 200)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertEqual(set(rep_stale.keys()), RELEASED_TOP_KEYS)
                self.assertEqual(rep_stale["research_finding"]["count"], 10)
                self.assertEqual(rep_stale["verification"]["status"], "historical_or_unverified")
                self.assertFalse(rep_stale["verification"]["independent_verification_available"])

                # 2. Matching current verification report attaches verified_current.
                _write_verification_report(reports_dir, run_id, agree=True)
                st_cur, rep_cur, _ = _http_json(base, "POST", "/api/research/report", mandatory_q)
                self.assertEqual(st_cur, 200)
                self.assertEqual(rep_cur["report_metadata"]["report_schema_version"], REPORT_SCHEMA_VERSION)
                self.assertEqual(rep_cur["report_metadata"]["warehouse_run_id"], run_id)
                self.assertEqual(rep_cur["verification"]["status"], "verified_current")
                self.assertTrue(rep_cur["verification"]["independent_verification_available"])
                self.assertTrue(rep_cur["verification"]["eligible_sets_agree"])

                # No sensitive strings, pseudonyms, raw SQL, or temp paths in released report.
                raw_cur = json.dumps(rep_cur)
                for forbidden in ("SELECT ", "ALT-PT-", "pt_", str(root), "hmac", "cohortiq_hmac"):
                    self.assertNotIn(forbidden, raw_cur)

                # 3. Custom query (T2D = 14 in alt dataset) does NOT claim mandatory verification.
                st_cust, rep_cust, _ = _http_json(
                    base, "POST", "/api/research/report", {"diagnosis_code": "44054006"}
                )
                self.assertEqual(st_cust, 200)
                self.assertEqual(rep_cust["research_finding"]["count"], 14)
                self.assertEqual(rep_cust["verification"]["scope"], "custom_query")
                self.assertEqual(rep_cust["verification"]["status"], "not_available")
                self.assertFalse(rep_cust["verification"]["independent_verification_available"])
                self.assertIn(
                    "not available for this specific query",
                    rep_cust["verification"]["message"].lower(),
                )

                # 4. Counts 0, 1, and 9 return identical canonical 3-key suppressed payload.
                s0_code, s0_body, _ = _http_json(base, "POST", "/api/research/report", {"diagnosis_code": "9990000"})
                s1_code, s1_body, _ = _http_json(base, "POST", "/api/research/report", {"diagnosis_code": "9990001"})
                s9_code, s9_body, _ = _http_json(base, "POST", "/api/research/report", {"diagnosis_code": "15777000"})
                expected_sup = {"status": "suppressed", "count": None, "message": SUPPRESSED_MESSAGE}
                self.assertEqual((s0_code, s0_body), (200, expected_sup))
                self.assertEqual((s1_code, s1_body), (200, expected_sup))
                self.assertEqual((s9_code, s9_body), (200, expected_sup))

                # 5. Reject client-supplied count, free-text question, unknown fields without echo.
                for bad in (
                    {"diagnosis_code": "44054006", "count": 99},
                    {"diagnosis_code": "44054006", "question": "ECHO_Q_FREE_TEXT"},
                    {"diagnosis_code": "44054006", "name": "ECHO_NAME_TXT"},
                    {"diagnosis_code": "44054006", "patient_id": "ECHO_PT_ID"},
                    {"diagnosis_code": "44054006", "unknown": "ECHO_UNK"},
                ):
                    bst, bbody, _ = _http_json(base, "POST", "/api/research/report", bad)
                    self.assertEqual(bst, 400)
                    raw_bad = json.dumps(bbody)
                    for tok in ("ECHO_Q_FREE_TEXT", "ECHO_NAME_TXT", "ECHO_PT_ID", "ECHO_UNK"):
                        self.assertNotIn(tok, raw_bad)

                # 6. Cross-origin blocked.
                ost, _, _ = _http_json(
                    base,
                    "POST",
                    "/api/research/report",
                    {"diagnosis_code": "44054006"},
                    headers={"Origin": "http://evil.example:8000"},
                )
                self.assertEqual(ost, 403)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)

            # Confirm warehouse and HMAC key bytes were never mutated.
            self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), db_hash_before)
            self.assertEqual(hashlib.sha256(key_path.read_bytes()).hexdigest(), key_hash_before)

    def test_live_warehouse_mandatory_report_smoke(self) -> None:
        db_path = Path("data/processed/cohortiq.db")
        reports_dir = Path("reports")
        if not db_path.is_file():
            self.skipTest("Main local warehouse not present.")

        rep = generate_research_report(db_path, reports_dir, get_preset("mandatory"))
        self.assertEqual(rep["status"], "released")
        self.assertEqual(rep["research_finding"]["count"], 66)
        self.assertEqual(rep["verification"]["status"], "verified_current")
        self.assertTrue(rep["verification"]["eligible_sets_agree"])


if __name__ == "__main__":
    unittest.main()
