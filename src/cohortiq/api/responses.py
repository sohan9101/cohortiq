"""Standardized, privacy-safe JSON response envelopes for the CohortIQ REST API."""

from __future__ import annotations

import json
from typing import Any

from cohortiq.research.privacy_guard import (
    SUPPRESSED_MESSAGE,
    assert_safe_research_output,
)


def suppressed_research_response() -> dict[str, Any]:
    """Return the canonical identical suppressed payload for counts 0 through 9.

    Intentionally excludes elapsed_ms, query metadata, or any hidden count fields.
    """
    return {
        "status": "suppressed",
        "count": None,
        "message": SUPPRESSED_MESSAGE,
    }


def released_research_response(count: int, explanation: str) -> dict[str, Any]:
    """Return the approved released payload for cohorts meeting k >= 10."""
    return {
        "status": "released",
        "count": count,
        "explanation": explanation,
    }


def error_response(code: str, message: str) -> dict[str, Any]:
    """Return a generic error envelope without echoing untrusted user input."""
    return {
        "status": "error",
        "code": code,
        "message": message,
    }


def serialize_safe_json(payload: dict[str, Any]) -> bytes:
    """Privacy-check and serialize a response dict strictly (disallowing NaN/Infinity)."""
    assert_safe_research_output(payload)
    return json.dumps(payload, allow_nan=False, separators=(",", ":")).encode("utf-8")
