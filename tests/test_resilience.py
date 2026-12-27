"""Automated tests for CohortIQ Phase 5.1 Pipeline Resilience Lab & Reusability."""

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
from cohortiq.resilience.fixtures import SYNTHETIC_REDACTION_MARKER
from cohortiq.resilience.runner import (
    SCENARIOS,
    run_all_scenarios,
    run_alternative_dataset_validation,
    run_scenario,
)


def _http_json(
    base_url: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class TestResilienceLab(unittest.TestCase):
    def test_all_eight_scenarios_pass_with_real_audit_checks(self) -> None:
        self.assertEqual(len(SCENARIOS), 8)
        payload = run_all_scenarios()
        self.assertEqual(payload["summary"]["total"], 8)
        self.assertEqual(payload["summary"]["passed"], 8)
        self.assertEqual(payload["summary"]["failed"], 0)
        self.assertEqual(payload["summary"]["errored"], 0)

        serialized = json.dumps(payload)
        self.assertNotIn(SYNTHETIC_REDACTION_MARKER, serialized)
        self.assertNotIn("SYN-CTRL-01", serialized)
        self.assertNotIn("SYN-ORPHAN-999", serialized)
        self.assertNotIn("cohortiq_resilience_", serialized)

    def test_temp_dir_cleanup_on_success_and_failure(self) -> None:
        captured: list[Path] = []

        def _capture(root: Path) -> None:
            captured.append(root)

        res_ok = run_scenario("invalid_calendar_date", _hook_after_create=_capture)
        self.assertEqual(res_ok["status"], "passed")
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0].exists())

        def _boom(root: Path) -> None:
            captured.append(root)
            raise RuntimeError("injected failure")

        res_err = run_scenario("invalid_calendar_date", _hook_after_create=_boom)
        self.assertEqual(res_err["status"], "error")
        self.assertEqual(len(captured), 2)
        self.assertFalse(captured[1].exists())

    def test_alternative_dataset_reusability_validation(self) -> None:
        res = run_alternative_dataset_validation()
        self.assertTrue(res["all_checks_passed"], msg=str(res["checks"]))
        self.assertEqual(res["passed_count"], res["total_checks"])
        self.assertTrue(res["checks"]["mandatory_count_exact_10_released"])
        self.assertTrue(res["checks"]["exact_eligible_set_matches_expected"])
        self.assertTrue(res["checks"]["age_exact_18_included"])
        self.assertTrue(res["checks"]["age_under_18_first_med_excluded"])
        self.assertTrue(res["checks"]["hba1c_exact_5_7_excluded"])
        self.assertTrue(res["checks"]["same_day_hba1c_excluded"])
        self.assertTrue(res["checks"]["multi_obs_and_dup_counted_once"])
        self.assertTrue(res["checks"]["missing_diagnosis_excluded"])
        self.assertTrue(res["checks"]["missing_medication_excluded"])
        self.assertTrue(res["checks"]["suppression_0_1_9_identical"])
        self.assertTrue(res["checks"]["stable_pseudonyms_across_runs"])

    def test_resilience_api_endpoints_security_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            srv = CohortIQHTTPServer(
                ("127.0.0.1", 0),
                db_path=root / "nonexistent_main.db",
                reports_dir=root / "reports",
            )
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # GET scenarios returns definitions only (no execution results).
                st, defs = _http_json(base, "GET", "/api/resilience/scenarios")
                self.assertEqual(st, 200)
                self.assertEqual(len(defs["scenarios"]), 8)
                for item in defs["scenarios"]:
                    self.assertNotIn("status", item)
                    self.assertNotIn("actual_outcome", item)

                # Single scenario works WITHOUT any main warehouse DB existing.
                st, single = _http_json(
                    base, "POST", "/api/resilience/run", {"scenario": "non_allowlisted_free_text"}
                )
                self.assertEqual(st, 200)
                self.assertEqual(single["result"]["status"], "passed")
                self.assertEqual(
                    set(single["result"].keys()),
                    {
                        "scenario_id",
                        "title",
                        "status",
                        "expected_behavior",
                        "actual_outcome",
                        "audit_reasons",
                        "target_table",
                        "synthetic_metrics",
                        "synthetic_elapsed_ms",
                    },
                )
                raw_single = json.dumps(single)
                self.assertNotIn(SYNTHETIC_REDACTION_MARKER, raw_single)
                self.assertNotIn("SYN-CTRL-", raw_single)
                self.assertNotIn("cohortiq_resilience_", raw_single)

                # Reject unknown scenario, unknown fields, and ambiguous payload without echo.
                bad_payloads = [
                    {"scenario": "UNKNOWN_ECHO_99"},
                    {"scenario": "invalid_calendar_date", "extra": "ECHO_EXTRA"},
                    {"scenario": "invalid_calendar_date", "run_all": True},
                    {"run_all": "yes"},
                    {},
                ]
                for bad in bad_payloads:
                    bst, bbody = _http_json(base, "POST", "/api/resilience/run", bad)
                    self.assertEqual(bst, 400)
                    raw_bad = json.dumps(bbody)
                    self.assertNotIn("UNKNOWN_ECHO_99", raw_bad)
                    self.assertNotIn("ECHO_EXTRA", raw_bad)

                # Concurrent lock protection returns 503 SERVER_BUSY while semaphore is held.
                acquired = srv.resilience_semaphore.acquire(blocking=False)
                self.assertTrue(acquired)
                try:
                    cst, cbody = _http_json(base, "POST", "/api/resilience/run", {"run_all": True})
                    self.assertEqual(cst, 503)
                    self.assertEqual(cbody["code"], "SERVER_BUSY")
                finally:
                    srv.resilience_semaphore.release()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
