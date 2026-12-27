"""HTTP security controls, strict JSON parsing, safe static path resolution, and logging."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import unquote

MAX_REQUEST_BODY_BYTES = 16 * 1024  # 16 KiB
REQUEST_READ_TIMEOUT_SECONDS = 5.0
QUERY_TIMEOUT_SECONDS = 5.0
MAX_CONCURRENT_RESEARCH_QUERIES = 4

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
CONTENT_LENGTH_RE = re.compile(r"^\d+$")
# Explicit manifest of approved static frontend assets (not merely extensions).
APPROVED_STATIC_ASSETS: frozenset[str] = frozenset(
    {"index.html", "app.css", "app.js", "favicon.svg", "favicon.ico"}
)

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    (
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'",
    ),
)


class RequestSecurityError(Exception):
    """Structured HTTP validation/security error carrying safe status, code, and message."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _parse_host_and_port(host_value: str) -> tuple[str, int | None] | None:
    raw = host_value.strip().lower()
    if not raw or any(ch.isspace() for ch in raw) or "/" in raw or "@" in raw:
        return None
    if raw.startswith("["):
        end = raw.find("]")
        if end == -1:
            return None
        ipv6 = raw[1:end]
        rest = raw[end + 1 :]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port = int(rest[1:])
            if not (1 <= port <= 65535):
                return None
            return ipv6, port
        return ipv6, None
    if ":" in raw:
        host, port_str = raw.rsplit(":", 1)
        if not port_str.isdigit():
            return None
        port = int(port_str)
        if not (1 <= port <= 65535):
            return None
        return host, port
    return raw, None


def validate_host_header(
    host_header: str | None,
    *,
    expected_port: int | None = None,
) -> tuple[bool, str | None, int | None]:
    """Allow only loopback Host headers matching the server port when supplied."""
    if not host_header:
        return False, None, None
    parsed = _parse_host_and_port(host_header)
    if parsed is None:
        return False, None, None
    host, port = parsed
    if host not in LOOPBACK_HOSTS:
        return False, None, None
    if expected_port is not None:
        effective_port = port if port is not None else 80
        if effective_port != expected_port:
            return False, None, None
    return True, host, port


def validate_origin_header(
    origin_header: str | None,
    *,
    expected_host: str | None = None,
    expected_port: int | None = None,
) -> bool:
    """Enforce exact same-origin (http://, loopback host, exact server port)."""
    if origin_header is None:
        return True
    raw = origin_header.strip().lower()
    if raw == "" or raw == "null":
        return False
    if not raw.startswith("http://"):
        return False
    rest = raw[len("http://") :]
    if "/" in rest or "?" in rest or "#" in rest:
        return False
    parsed = _parse_host_and_port(rest)
    if parsed is None:
        return False
    origin_host, origin_port = parsed
    if origin_host not in LOOPBACK_HOSTS:
        return False
    effective_origin_port = origin_port if origin_port is not None else 80
    if expected_port is not None and effective_origin_port != expected_port:
        return False
    if expected_host is not None and origin_host != expected_host:
        return False
    return True


def _no_duplicate_keys_object_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, val in pairs:
        if key in obj:
            raise RequestSecurityError(400, "DUPLICATE_JSON_KEY", "Duplicate JSON keys are not permitted.")
        obj[key] = val
    return obj


def _reject_non_finite_constant(token: str) -> Any:
    raise RequestSecurityError(400, "INVALID_JSON_NUMBER", "Non-finite numeric constants are not permitted.")


def read_strict_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    """Validate framing, content type, size, UTF-8, and strict JSON syntax."""
    # Reject unsupported or ambiguous framing (prevents request smuggling).
    if handler.headers.get_all("Transfer-Encoding"):
        raise RequestSecurityError(
            400, "UNSUPPORTED_TRANSFER_ENCODING", "Transfer-Encoding is not supported."
        )

    cl_values = handler.headers.get_all("Content-Length")
    if not cl_values:
        raise RequestSecurityError(
            400, "MISSING_CONTENT_LENGTH", "Content-Length header is required."
        )
    if len(cl_values) != 1:
        raise RequestSecurityError(
            400, "AMBIGUOUS_CONTENT_LENGTH", "Multiple Content-Length headers are not permitted."
        )

    cl_raw = cl_values[0].strip()
    if not CONTENT_LENGTH_RE.match(cl_raw):
        raise RequestSecurityError(
            400, "INVALID_CONTENT_LENGTH", "Content-Length header is invalid."
        )
    content_length = int(cl_raw)
    if content_length > MAX_REQUEST_BODY_BYTES:
        raise RequestSecurityError(
            413, "REQUEST_TOO_LARGE", "Request body exceeds the maximum allowed size of 16 KiB."
        )

    ct_values = handler.headers.get_all("Content-Type")
    if not ct_values or len(ct_values) != 1:
        raise RequestSecurityError(
            415, "UNSUPPORTED_CONTENT_TYPE", "Content-Type must be application/json."
        )
    ct_raw = ct_values[0].strip().lower()
    ct_parts = [p.strip() for p in ct_raw.split(";")]
    media_type = ct_parts[0]
    if media_type != "application/json":
        raise RequestSecurityError(
            415, "UNSUPPORTED_CONTENT_TYPE", "Content-Type must be application/json."
        )
    for param in ct_parts[1:]:
        if param.startswith("charset=") and param != "charset=utf-8":
            raise RequestSecurityError(
                415, "UNSUPPORTED_CHARSET", "Only UTF-8 JSON requests are supported."
            )

    if content_length == 0:
        raise RequestSecurityError(400, "EMPTY_BODY", "Request body cannot be empty.")

    try:
        raw_bytes = handler.rfile.read(content_length)
    except OSError as exc:
        raise RequestSecurityError(408, "READ_TIMEOUT", "Request body read timed out.") from exc

    if len(raw_bytes) != content_length:
        raise RequestSecurityError(400, "INCOMPLETE_BODY", "Request body was incomplete.")

    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise RequestSecurityError(400, "INVALID_UTF8", "Request body must be valid UTF-8.") from exc

    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys_object_pairs_hook,
            parse_constant=_reject_non_finite_constant,
        )
    except RequestSecurityError:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise RequestSecurityError(400, "MALFORMED_JSON", "Request body must be valid JSON.") from exc

    if not isinstance(parsed, dict):
        raise RequestSecurityError(400, "INVALID_JSON_OBJECT", "Request body must be a JSON object.")
    return parsed


def resolve_safe_static_asset(
    static_dir: Path | None,
    raw_path: str,
    *,
    approved_assets: frozenset[str] = APPROVED_STATIC_ASSETS,
) -> Path | None:
    """Safely resolve an explicitly approved static asset inside `static_dir`.

    Uses an explicit asset manifest (not merely file extensions) and blocks
    directory listing, traversal, encoded traversal, backslash traversal,
    null bytes, hidden files, and symlink escapes.
    """
    if static_dir is None or not static_dir.is_dir():
        return None
    if "\x00" in raw_path or "\\" in raw_path:
        return None

    # Decode twice to detect double-encoded traversal sequences.
    once = unquote(raw_path)
    twice = unquote(once)
    for variant in (raw_path, once, twice):
        if "\x00" in variant or "\\" in variant or ".." in variant:
            return None

    rel = twice.lstrip("/")
    if not rel or rel.endswith("/"):
        return None

    # Explicit manifest enforcement (exact relative path match).
    if rel not in approved_assets:
        return None

    parts = rel.split("/")
    if any(not p or p.startswith(".") for p in parts):
        return None

    static_root = static_dir.resolve()
    candidate = static_root.joinpath(*parts)
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(static_root)
    except (OSError, ValueError):
        return None

    if not resolved.is_file():
        return None
    return resolved


def log_safe_event(
    *,
    method: str,
    route_id: str,
    status_code: int,
    error_code: str | None = None,
) -> None:
    """Emit a safe structured log line containing no raw URLs, IDs, or user inputs."""
    event: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "method": method,
        "route": route_id,
        "status": status_code,
    }
    if error_code:
        event["error"] = error_code
    print(json.dumps(event, separators=(",", ":")), file=sys.stderr, flush=True)
