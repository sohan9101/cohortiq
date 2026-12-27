"""Integration tests for the CohortIQ Phase 3 loopback REST API."""

from __future__ import annotations

import concurrent.futures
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
from cohortiq.research.privacy_guard import SUPPRESSED_MESSAGE


def _build_api_fixture(raw_dir: Path) -> None:
    """Create 12 synthetic patients with controllable cohort counts (0, 1, 9, 10, 12)."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    p_lines = ["Id,BIRTHDATE,DEATHDATE,FIRST,LAST,ADDRESS,GENDER,RACE,ETHNICITY,MARITAL"]
    c_lines = ["START,STOP,PATIENT,CODE,DESCRIPTION"]
    m_lines = ["START,STOP,PATIENT,CODE,DESCRIPTION"]
    o_lines = ["DATE,PATIENT,CODE,DESCRIPTION,VALUE,UNITS,TYPE"]

    for i in range(12):
        pid = f"SYN-PT-{i:03d}"
        p_lines.append(f"{pid},1980-01-15,,SecretFirst{i},SecretLast{i},123 Private Ln,F,white,nonhispanic,M")
        # 10 patients have T2D 44054006 (exact release boundary k=10!)
        if i < 10:
            c_lines.append(f"2019-01-01,,{pid},44054006,Diabetes")
        # 9 patients have prediabetes 15777000 (exact suppression boundary k=9!)
        if i < 9:
            c_lines.append(f"2019-01-01,,{pid},15777000,Prediabetes")
        # 1 patient has rare code 9990001 (k=1 -> suppressed!)
        if i == 0:
            c_lines.append(f"2019-01-01,,{pid},9990001,Rare synthetic condition")
        # All 12 take metformin after turning 18
        m_lines.append(f"2020-05-01T12:00:00Z,,{pid},860975,24 HR Metformin hydrochloride 500 MG")
        # First 10 have HbA1c > 5.7% after first metformin date
        if i < 10:
            o_lines.append(f"2020-06-01T10:00:00Z,{pid},4548-4,HbA1c,6.4,%,numeric")
        else:
            o_lines.append(f"2020-06-01T10:00:00Z,{pid},4548-4,HbA1c,5.4,%,numeric")

    (raw_dir / "patients.csv").write_text("\n".join(p_lines) + "\n", encoding="utf-8")
    (raw_dir / "conditions.csv").write_text("\n".join(c_lines) + "\n", encoding="utf-8")
    (raw_dir / "medications.csv").write_text("\n".join(m_lines) + "\n", encoding="utf-8")
    (raw_dir / "observations.csv").write_text("\n".join(o_lines) + "\n", encoding="utf-8")


def _http_json(
    base_url: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, json.loads(raw), hdrs
    except HTTPError as err:
        raw = err.read().decode("utf-8")
        hdrs = {k.lower(): v for k, v in err.headers.items()}
        return err.code, json.loads(raw), hdrs


class TestAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raw_dir = self.root / "raw"
        self.db_path = self.root / "processed" / "cohortiq.db"
        self.reports_dir = self.root / "reports"
        self.key_path = self.root / "secrets" / "hmac.key"
        _build_api_fixture(self.raw_dir)
        run_etl_pipeline(
            data_dir=self.raw_dir,
            db_path=self.db_path,
            reports_dir=self.reports_dir,
            key_path=self.key_path,
        )
        # Write a synthetic historical verification report (no matching run_id).
        (self.reports_dir / "research_verification.json").write_text(
            json.dumps(
                {
                    "primary_sql": {"status": "released", "count": 10},
                    "independent_raw_csv": {"status": "released", "count": 10},
                    "agreement": {
                        "eligible_sets_agree": True,
                        "only_in_primary_count": 0,
                        "only_in_independent_count": 0,
                    },
                }
            ),
            encoding="utf-8",
        )
        self.server = CohortIQHTTPServer(
            ("127.0.0.1", 0),
            db_path=self.db_path,
            reports_dir=self.reports_dir,
            static_dir=Path(__file__).resolve().parents[1] / "src" / "cohortiq" / "dashboard" / "static",
        )
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def test_health_and_overview_and_root(self) -> None:
        with urlopen(f"{self.base_url}/", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("CohortIQ", html)
            self.assertIn("/static/app.js", html)
            self.assertIn("/static/app.css", html)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")

        for asset in ("/static/app.css", "/static/app.js", "/static/favicon.svg"):
            with urlopen(f"{self.base_url}{asset}", timeout=5) as aresp:
                self.assertEqual(aresp.status, 200)
                self.assertEqual(aresp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn("default-src 'self'", aresp.headers.get("Content-Security-Policy", ""))

        # Verify no hardcoded mandatory result count in static frontend files.
        static_dir = Path(__file__).resolve().parents[1] / "src" / "cohortiq" / "dashboard" / "static"
        self.assertNotIn("innerHTML", (static_dir / "app.js").read_text(encoding="utf-8"))
        self.assertNotIn("http://", (static_dir / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn("https://", (static_dir / "index.html").read_text(encoding="utf-8"))

        st, health, hdrs = _http_json(self.base_url, "GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["warehouse_ready"])
        self.assertTrue(health["schema_compatible"])
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertIn("default-src 'self'", hdrs.get("content-security-policy", ""))
        self.assertNotIn("access-control-allow-origin", hdrs)

        st, ov, _ = _http_json(self.base_url, "GET", "/api/overview")
        self.assertEqual(st, 200)
        self.assertEqual(ov["etl_reconciliation_records"]["source_rows_total"], 56)
        self.assertEqual(ov["warehouse_counts"]["distinct_patients"]["count"], 12)
        self.assertEqual(ov["warehouse_counts"]["clinical_record_counts"]["observations"], 12)
        self.assertEqual(ov["verification_status"], "historical_or_unverified")

    def test_presets_listing_contains_no_counts(self) -> None:
        st, body, _ = _http_json(self.base_url, "GET", "/api/presets")
        self.assertEqual(st, 200)
        ids = [p["id"] for p in body["presets"]]
        self.assertIn("mandatory", ids)
        for item in body["presets"]:
            self.assertNotIn("count", item)
            self.assertIn("query", item)

    def test_mandatory_preset_released_at_10_and_suppressed_at_0_1_9(self) -> None:
        st, rel, _ = _http_json(self.base_url, "POST", "/api/research/preset", {"preset": "mandatory"})
        self.assertEqual(st, 200)
        self.assertEqual(rel["status"], "released")
        self.assertEqual(rel["count"], 10)
        self.assertIn("explanation", rel)
        self.assertNotIn("SecretFirst", json.dumps(rel))

        expected_sup = {
            "status": "suppressed",
            "count": None,
            "message": SUPPRESSED_MESSAGE,
        }
        # count = 0
        st0, r0, _ = _http_json(self.base_url, "POST", "/api/research/query", {"diagnosis_code": "000000"})
        # count = 1
        st1, r1, _ = _http_json(self.base_url, "POST", "/api/research/query", {"diagnosis_code": "9990001"})
        # count = 9
        st9, r9, _ = _http_json(self.base_url, "POST", "/api/research/query", {"diagnosis_code": "15777000"})
        self.assertEqual((st0, st1, st9), (200, 200, 200))
        self.assertEqual(r0, expected_sup)
        self.assertEqual(r1, expected_sup)
        self.assertEqual(r9, expected_sup)

    def test_quality_privacy_verification_endpoints(self) -> None:
        st_q, q, _ = _http_json(self.base_url, "GET", "/api/quality")
        self.assertEqual(st_q, 200)
        self.assertTrue(q["all_reconciled"])
        self.assertNotIn("audit_events", q)
        self.assertNotIn("source_row_number", json.dumps(q))

        st_p, p, _ = _http_json(self.base_url, "GET", "/api/privacy")
        self.assertEqual(st_p, 200)
        self.assertEqual(p["minimum_cohort_size"], 10)
        joined = json.dumps(p).lower()
        self.assertIn("differencing", joined)
        self.assertIn("not claim hipaa", joined)

        st_v, v, _ = _http_json(self.base_url, "GET", "/api/verification")
        self.assertEqual(st_v, 200)
        self.assertEqual(v["report_status"], "historical_or_unverified")
        self.assertTrue(v["agreement"]["eligible_sets_agree"])
        self.assertNotIn("only_in_primary_count", v["agreement"])

        # Mismatched warehouse_run_id must NOT be marked current.
        (self.reports_dir / "research_verification.json").write_text(
            json.dumps(
                {
                    "warehouse_run_id": "mismatched-run-id-0000",
                    "primary_sql": {"status": "released", "count": 10},
                    "independent_raw_csv": {"status": "released", "count": 10},
                    "agreement": {"eligible_sets_agree": True},
                }
            ),
            encoding="utf-8",
        )
        st_vm, vm, _ = _http_json(self.base_url, "GET", "/api/verification")
        self.assertEqual(st_vm, 200)
        self.assertEqual(vm["report_status"], "historical_or_unverified")

        # Matching warehouse_run_id IS marked current.
        import sqlite3

        conn = sqlite3.connect(f"file:{self.db_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            current_run_id = conn.execute(
                "SELECT run_id FROM pipeline_runs ORDER BY started_at_utc DESC LIMIT 1;"
            ).fetchone()[0]
        finally:
            conn.close()
        (self.reports_dir / "research_verification.json").write_text(
            json.dumps(
                {
                    "warehouse_run_id": current_run_id,
                    "primary_sql": {"status": "released", "count": 10},
                    "independent_raw_csv": {"status": "released", "count": 10},
                    "agreement": {"eligible_sets_agree": True},
                }
            ),
            encoding="utf-8",
        )
        st_vc, vc, _ = _http_json(self.base_url, "GET", "/api/verification")
        self.assertEqual(st_vc, 200)
        self.assertEqual(vc["report_status"], "current")

    def test_missing_warehouse_and_malformed_reports(self) -> None:
        # Corrupt reports directory safely
        (self.reports_dir / "etl_summary.json").write_text("{broken json", encoding="utf-8")
        (self.reports_dir / "research_verification.json").unlink()
        st_q, q, _ = _http_json(self.base_url, "GET", "/api/quality")
        self.assertEqual(st_q, 200)
        self.assertEqual(q["status"], "unavailable")
        st_v, v, _ = _http_json(self.base_url, "GET", "/api/verification")
        self.assertEqual(st_v, 200)
        self.assertEqual(v["status"], "unavailable")

        # Separate server pointing to missing warehouse DB
        missing_srv = CohortIQHTTPServer(
            ("127.0.0.1", 0),
            db_path=self.root / "does_not_exist.db",
            reports_dir=self.reports_dir,
        )
        mport = missing_srv.server_address[1]
        mt = threading.Thread(target=missing_srv.serve_forever, daemon=True)
        mt.start()
        try:
            st_h, h, _ = _http_json(f"http://127.0.0.1:{mport}", "GET", "/api/health")
            self.assertEqual(st_h, 503)
            self.assertFalse(h["warehouse_ready"])
            st_r, r, _ = _http_json(
                f"http://127.0.0.1:{mport}", "POST", "/api/research/preset", {"preset": "mandatory"}
            )
            self.assertEqual(st_r, 503)
            self.assertNotIn("does_not_exist", json.dumps(r))
        finally:
            missing_srv.shutdown()
            missing_srv.server_close()
            mt.join(timeout=3)

    def test_concurrent_requests_safe(self) -> None:
        def _call(idx: int) -> int:
            if idx % 2 == 0:
                st, body, _ = _http_json(self.base_url, "POST", "/api/research/preset", {"preset": "mandatory"})
                self.assertEqual(body["count"], 10)
                return st
            st, _, _ = _http_json(self.base_url, "GET", "/api/overview")
            return st

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(_call, range(12)))
        self.assertEqual(statuses, [200] * 12)


if __name__ == "__main__":
    unittest.main()
