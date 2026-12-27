"""Security regression and hardening tests for the CohortIQ Phase 3 REST API."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from cohortiq.api.security import MAX_REQUEST_BODY_BYTES
from cohortiq.api.server import CohortIQHTTPServer
from cohortiq.etl.pipeline import run_etl_pipeline


def _raw_http_request(host: str, port: int, raw_request: bytes) -> tuple[int, dict[str, str], str]:
    with socket.create_connection((host, port), timeout=5) as sock:
        sock.sendall(raw_request)
        chunks: list[bytes] = []
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
    full = b"".join(chunks).decode("utf-8", errors="replace")
    head, _, body = full.partition("\r\n\r\n")
    lines = head.split("\r\n")
    status_code = int(lines[0].split(" ")[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status_code, headers, body


class TestAPISecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        raw_dir = self.root / "raw"
        raw_dir.mkdir()
        (raw_dir / "patients.csv").write_text(
            "Id,BIRTHDATE,DEATHDATE,GENDER,RACE,ETHNICITY,MARITAL\n"
            "11111111-1111-1111-1111-111111111111,1980-01-01,,F,white,nonhispanic,M\n",
            encoding="utf-8",
        )
        (raw_dir / "conditions.csv").write_text("START,STOP,PATIENT,CODE,DESCRIPTION\n", encoding="utf-8")
        (raw_dir / "medications.csv").write_text("START,STOP,PATIENT,CODE,DESCRIPTION\n", encoding="utf-8")
        (raw_dir / "observations.csv").write_text("DATE,PATIENT,CODE,DESCRIPTION,VALUE,UNITS,TYPE\n", encoding="utf-8")
        self.db_path = self.root / "processed" / "cohortiq.db"
        self.reports_dir = self.root / "reports"
        self.static_dir = self.root / "static"
        self.static_dir.mkdir()
        (self.static_dir / "app.css").write_text("body { margin: 0; }", encoding="utf-8")
        (self.static_dir / "unapproved.css").write_text("body { color: red; }", encoding="utf-8")
        (self.static_dir / ".hidden").write_text("nope", encoding="utf-8")
        run_etl_pipeline(
            data_dir=raw_dir,
            db_path=self.db_path,
            reports_dir=self.reports_dir,
            key_path=self.root / "secrets" / "hmac.key",
        )
        self.server = CohortIQHTTPServer(
            ("127.0.0.1", 0),
            db_path=self.db_path,
            reports_dir=self.reports_dir,
            static_dir=self.static_dir,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _post_raw(
        self,
        path: str,
        payload_bytes: bytes,
        *,
        content_type: str = "application/json",
        host: str | None = None,
        extra_headers: str = "",
    ) -> tuple[int, dict[str, str], str]:
        h = host if host is not None else f"127.0.0.1:{self.port}"
        req = (
            f"POST {path} HTTP/1.1\r\n"
            f"Host: {h}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(payload_bytes)}\r\n"
            f"{extra_headers}"
            "\r\n"
        ).encode("ascii") + payload_bytes
        return _raw_http_request("127.0.0.1", self.port, req)

    def test_host_and_origin_validation(self) -> None:
        st, _, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            b"GET /api/health HTTP/1.1\r\nHost: evil.example.com\r\n\r\n",
        )
        self.assertEqual(st, 400)

        wrong_port = self.port + 1 if self.port < 65535 else self.port - 1
        st_hp, _, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{wrong_port}\r\n\r\n".encode(),
        )
        self.assertEqual(st_hp, 400)

        st_o, _, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: https://evil.example.com\r\n\r\n".encode(),
        )
        self.assertEqual(st_o, 403)

        st_op, _, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://127.0.0.1:{wrong_port}\r\n\r\n".encode(),
        )
        self.assertEqual(st_op, 403)

        st_oh, _, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://localhost:{self.port}\r\n\r\n".encode(),
        )
        self.assertEqual(st_oh, 403)

        st_ok, _, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://127.0.0.1:{self.port}\r\n\r\n".encode(),
        )
        self.assertEqual(st_ok, 200)

    def test_strict_json_and_framing_errors(self) -> None:
        # Malformed JSON
        st, _, body = self._post_raw("/api/research/query", b"{bad json")
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["code"], "MALFORMED_JSON")

        # Duplicate JSON keys
        st, _, body = self._post_raw("/api/research/query", b'{"diagnosis_code":"1","diagnosis_code":"2"}')
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["code"], "DUPLICATE_JSON_KEY")

        # Non-finite number
        st, _, body = self._post_raw(
            "/api/research/query",
            b'{"lab_code":"4548-4","lab_operator":">","lab_threshold":NaN}',
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["code"], "INVALID_JSON_NUMBER")

        # Invalid UTF-8
        st, _, body = self._post_raw("/api/research/query", b"\xff\xfe\xfa")
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["code"], "INVALID_UTF8")

        # Oversized body (> 16 KiB)
        st, _, body = self._post_raw("/api/research/query", b" " * (MAX_REQUEST_BODY_BYTES + 1))
        self.assertEqual(st, 413)

        # Unsupported Content-Type
        st, _, _ = self._post_raw("/api/research/query", b'{"diagnosis_code":"44054006"}', content_type="text/plain")
        self.assertEqual(st, 415)

        # Transfer-Encoding rejected
        st, _, body = self._post_raw(
            "/api/research/query",
            b'{"diagnosis_code":"44054006"}',
            extra_headers="Transfer-Encoding: chunked\r\n",
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["code"], "UNSUPPORTED_TRANSFER_ENCODING")

        # Duplicate Content-Length rejected
        st, _, body = _raw_http_request(
            "127.0.0.1",
            self.port,
            (
                f"POST /api/research/query HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: 2\r\n"
                "Content-Length: 2\r\n\r\n{}"
            ).encode("ascii"),
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(body)["code"], "AMBIGUOUS_CONTENT_LENGTH")

    def test_validation_injection_and_no_echo(self) -> None:
        bad_payloads = [
            {"preset": "SUPER_SECRET_INVALID_PRESET"},
            {"diagnosis_code": "44054006", "unknown_field": "ECHO_TOKEN_1"},
            {"diagnosis_code": "44054006' OR 1=1 --"},
            {"lab_code": "4548-4", "lab_operator": "LIKE", "lab_threshold": 5.7},
            {"diagnosis_code": "44054006", "patient_id": "ECHO_TOKEN_2"},
            {"diagnosis_code": "44054006", "birth_date": "1980-01-01"},
        ]
        for idx, payload in enumerate(bad_payloads):
            path = "/api/research/preset" if idx == 0 else "/api/research/query"
            st, _, raw = self._post_raw(path, json.dumps(payload).encode("utf-8"))
            self.assertEqual(st, 400)
            self.assertNotIn("SUPER_SECRET_INVALID_PRESET", raw)
            self.assertNotIn("ECHO_TOKEN_1", raw)
            self.assertNotIn("ECHO_TOKEN_2", raw)
            self.assertNotIn("OR 1=1", raw)

    def test_methods_unknown_routes_and_traversal_blocked(self) -> None:
        st, hdrs, _ = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"DELETE /api/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode(),
        )
        self.assertEqual(st, 405)
        self.assertEqual(hdrs.get("allow"), "GET")

        blocked_paths = [
            "/api/unknown",
            "/data/raw/patients.csv",
            "/data/processed/cohortiq.db",
            "/data/secrets/cohortiq_hmac.key",
            "/reports/private/secret.txt",
            "/static/../raw/patients.csv",
            "/static/%2e%2e/raw/patients.csv",
            "/static/%252e%252e/raw/patients.csv",
            "/static/..\\raw\\patients.csv",
            "/static/.hidden",
            "/static/unapproved.css",
        ]
        for bp in blocked_paths:
            st, _, _ = _raw_http_request(
                "127.0.0.1",
                self.port,
                f"GET {bp} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode(),
            )
            self.assertIn(st, (400, 404), msg=f"Path was not blocked: {bp} -> {st}")

        # Approved static asset serves cleanly
        st, _, body = _raw_http_request(
            "127.0.0.1",
            self.port,
            f"GET /static/app.css HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode(),
        )
        self.assertEqual(st, 200)
        self.assertIn("margin: 0", body)


if __name__ == "__main__":
    unittest.main()
