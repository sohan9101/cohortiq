"""Local loopback-only ThreadingHTTPServer for CohortIQ Phase 3."""

from __future__ import annotations

import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cohortiq.api.responses import error_response, serialize_safe_json
from cohortiq.api.routes import ALLOWED_ROUTES, ROOT_HTML, handle_get_route, handle_post_route
from cohortiq.api.security import (
    MAX_CONCURRENT_RESEARCH_QUERIES,
    REQUEST_READ_TIMEOUT_SECONDS,
    SECURITY_HEADERS,
    RequestSecurityError,
    log_safe_event,
    read_strict_json_body,
    resolve_safe_static_asset,
    validate_host_header,
    validate_origin_header,
)


class CohortIQHTTPServer(ThreadingHTTPServer):
    """Multi-threaded loopback HTTP server holding immutable shared configuration."""

    allow_reuse_address = True
    daemon_threads = True
    # Increase listen backlog above the inherited default of 5 to avoid
    # intermittent loopback TCP connection drops under concurrent local requests.
    request_queue_size = 64

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        db_path: Path,
        reports_dir: Path,
        static_dir: Path | None = None,
        max_concurrent_queries: int = MAX_CONCURRENT_RESEARCH_QUERIES,
    ) -> None:
        self.db_path = db_path
        self.reports_dir = reports_dir
        self.static_dir = static_dir
        self.query_semaphore = threading.Semaphore(max_concurrent_queries)
        self.resilience_semaphore = threading.Semaphore(1)
        super().__init__(server_address, CohortIQRequestHandler)


class CohortIQRequestHandler(BaseHTTPRequestHandler):
    """Hardened stdlib request handler with explicit routes and safe logging."""

    protocol_version = "HTTP/1.1"
    server_version = "CohortIQ"
    sys_version = ""
    timeout = REQUEST_READ_TIMEOUT_SECONDS

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress default BaseHTTPRequestHandler logging (prevents printing raw URLs/inputs).
        return

    def _send_bytes(
        self,
        status_code: int,
        payload: bytes,
        content_type: str,
        *,
        extra_headers: tuple[tuple[str, str], ...] = (),
        send_body: bool = True,
    ) -> None:
        self.send_response(status_code)
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        if send_body:
            self.wfile.write(payload)

    def _send_json(
        self,
        status_code: int,
        body: dict[str, Any],
        *,
        route_id: str,
        error_code: str | None = None,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        try:
            payload = serialize_safe_json(body)
        except Exception:
            status_code = 500
            error_code = "SERIALIZATION_ERROR"
            payload = serialize_safe_json(
                error_response("INTERNAL_ERROR", "An internal error occurred while preparing the response.")
            )
        self._send_bytes(
            status_code,
            payload,
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
        )
        log_safe_event(
            method=self.command,
            route_id=route_id,
            status_code=status_code,
            error_code=error_code,
        )

    def _check_host_and_origin(self) -> bool:
        expected_port = int(self.server.server_address[1])
        host_vals = self.headers.get_all("Host")
        if not host_vals or len(host_vals) != 1:
            self._send_json(
                400,
                error_response("INVALID_HOST", "Request Host header is not permitted."),
                route_id="invalid_host",
                error_code="INVALID_HOST",
            )
            return False

        host_ok, req_host, _ = validate_host_header(host_vals[0], expected_port=expected_port)
        if not host_ok:
            self._send_json(
                400,
                error_response("INVALID_HOST", "Request Host header is not permitted."),
                route_id="invalid_host",
                error_code="INVALID_HOST",
            )
            return False

        origin_vals = self.headers.get_all("Origin")
        if origin_vals:
            if len(origin_vals) != 1 or not validate_origin_header(
                origin_vals[0],
                expected_host=req_host,
                expected_port=expected_port,
            ):
                self._send_json(
                    403,
                    error_response("INVALID_ORIGIN", "Request Origin header is not permitted."),
                    route_id="invalid_origin",
                    error_code="INVALID_ORIGIN",
                )
                return False
        return True

    def _dispatch(self) -> None:
        assert isinstance(self.server, CohortIQHTTPServer)
        if not self._check_host_and_origin():
            return

        # Extract path component safely; never log raw URL or query strings.
        raw_target = self.path or "/"
        if "\x00" in raw_target or "\\" in raw_target:
            self._send_json(
                400,
                error_response("INVALID_PATH", "Requested path is invalid."),
                route_id="invalid_path",
                error_code="INVALID_PATH",
            )
            return

        route = urlsplit(raw_target).path
        allowed_methods = ALLOWED_ROUTES.get(route)

        if allowed_methods is not None:
            if self.command not in allowed_methods:
                self._send_json(
                    405,
                    error_response("METHOD_NOT_ALLOWED", "HTTP method is not allowed for this endpoint."),
                    route_id=route,
                    error_code="METHOD_NOT_ALLOWED",
                    extra_headers=(("Allow", ", ".join(allowed_methods)),),
                )
                return

            if route == "/" and self.command == "GET":
                index_asset = resolve_safe_static_asset(self.server.static_dir, "index.html")
                if index_asset is not None:
                    self._send_bytes(200, index_asset.read_bytes(), "text/html; charset=utf-8")
                else:
                    html_bytes = ROOT_HTML.encode("utf-8")
                    self._send_bytes(200, html_bytes, "text/html; charset=utf-8")
                log_safe_event(method="GET", route_id="/", status_code=200)
                return

            if self.command == "GET":
                status, payload = handle_get_route(
                    route,
                    db_path=self.server.db_path,
                    reports_dir=self.server.reports_dir,
                )
                err_code = payload.get("code") if status >= 400 else None
                self._send_json(status, payload, route_id=route, error_code=err_code)
                return

            if self.command == "POST":
                try:
                    body = read_strict_json_body(self)
                except RequestSecurityError as exc:
                    self._send_json(
                        exc.status_code,
                        error_response(exc.code, exc.message),
                        route_id=route,
                        error_code=exc.code,
                    )
                    return

                status, payload = handle_post_route(
                    route,
                    body,
                    db_path=self.server.db_path,
                    reports_dir=self.server.reports_dir,
                    query_semaphore=self.server.query_semaphore,
                    resilience_semaphore=self.server.resilience_semaphore,
                )
                err_code = payload.get("code") if status >= 400 else None
                self._send_json(status, payload, route_id=route, error_code=err_code)
                return

        # Dedicated static asset directory only (never serves repository root).
        if self.command == "GET" and route.startswith("/static/"):
            rel_asset = route[len("/static/") :]
            asset_path = resolve_safe_static_asset(self.server.static_dir, rel_asset)
            if asset_path is None:
                self._send_json(
                    404,
                    error_response("NOT_FOUND", "Requested resource was not found."),
                    route_id="static_not_found",
                    error_code="NOT_FOUND",
                )
                return
            mime, _ = mimetypes.guess_type(asset_path.name)
            self._send_bytes(200, asset_path.read_bytes(), mime or "application/octet-stream")
            log_safe_event(method="GET", route_id="/static/*", status_code=200)
            return

        self._send_json(
            404,
            error_response("NOT_FOUND", "Requested endpoint was not found."),
            route_id="unknown",
            error_code="NOT_FOUND",
        )

    def _safe_handle(self) -> None:
        try:
            self._dispatch()
        except Exception:
            try:
                self._send_json(
                    500,
                    error_response("INTERNAL_ERROR", "An unexpected internal error occurred."),
                    route_id="internal_error",
                    error_code="INTERNAL_ERROR",
                )
            except Exception:
                pass

    def do_GET(self) -> None:  # noqa: N802
        self._safe_handle()

    def do_POST(self) -> None:  # noqa: N802
        self._safe_handle()

    def do_PUT(self) -> None:  # noqa: N802
        self._safe_handle()

    def do_DELETE(self) -> None:  # noqa: N802
        self._safe_handle()

    def do_PATCH(self) -> None:  # noqa: N802
        self._safe_handle()

    def do_HEAD(self) -> None:  # noqa: N802
        self._safe_handle()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._safe_handle()
