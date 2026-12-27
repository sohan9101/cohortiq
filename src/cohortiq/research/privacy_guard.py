"""Centralized privacy guard for every researcher-facing query output.

Policy:
- Minimum releasable cohort size is 10.
- Counts from 0 through 9 ALWAYS return the exact same generic suppressed response
  (never revealing the underlying count or whether it is zero).
- Never emit patient IDs, pseudonyms, SSNs, raw SQL errors, or secret keys.

LIMITATION & DIFFERENCING RISK:
Threshold suppression alone does NOT guarantee complete anonymity. An adversary
who issues repeated overlapping queries (e.g., all adult T2D metformin patients
minus the same query with one added filter) can infer small suppressed counts by
subtraction (a differencing attack). Future production mitigations include:
  1. Query-history auditing and anomaly detection.
  2. Complementary suppression across linked tables/cells.
  3. Minimum cohort-overlap (query-set-size) controls.
  4. Differential privacy / per-researcher privacy budgets.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

MIN_COHORT_SIZE = 10
SUPPRESSED_MESSAGE = "Result withheld because it does not meet the minimum cohort size."

UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PSEUDONYM_RE = re.compile(r"\b(?:pt|en|py)_[0-9a-f]{32,64}\b")
# Common non-UUID synthetic ID patterns or identifying key labels.
SUSPICIOUS_LABEL_RE = re.compile(
    r'"(?:patient_key|patient_id|birth_date|birthdate|ssn|address|drivers|passport)"\s*:',
    re.IGNORECASE,
)


def apply_cohort_threshold(raw_count: int) -> dict[str, Any]:
    """Apply the centralized minimum-cohort-size rule (k >= 10).

    Counts 0 through 9 produce identical output dicts with `count=None`.
    """
    if not isinstance(raw_count, int) or isinstance(raw_count, bool) or raw_count < 0:
        raise ValueError("Cohort count must be a non-negative integer.")
    if raw_count < MIN_COHORT_SIZE:
        return {
            "status": "suppressed",
            "count": None,
            "message": SUPPRESSED_MESSAGE,
        }
    return {
        "status": "released",
        "count": raw_count,
        "message": None,
    }


def safe_error_message() -> str:
    """Return a generic error message without leaking SQL or source values."""
    return "Query execution failed due to an internal validation or database error."


def assert_safe_research_output(
    payload: dict[str, Any],
    *,
    forbidden_tokens: tuple[str, ...] = (),
) -> None:
    """Verify a public research response contains no identifiers, secrets, or PII fields."""
    text = json.dumps(payload, default=str)
    if UUID_RE.search(text):
        raise RuntimeError("Privacy guard blocked output: UUID-like identifier detected.")
    if SSN_RE.search(text):
        raise RuntimeError("Privacy guard blocked output: SSN-like pattern detected.")
    if PSEUDONYM_RE.search(text):
        raise RuntimeError("Privacy guard blocked output: pseudonymous token detected.")
    if SUSPICIOUS_LABEL_RE.search(text):
        raise RuntimeError("Privacy guard blocked output: restricted field name detected.")

    env_key = os.environ.get("COHORTIQ_HMAC_KEY", "").strip()
    if env_key and len(env_key) >= 12 and env_key in text:
        raise RuntimeError("Privacy guard blocked output: secret key material detected.")

    for token in forbidden_tokens:
        if token and len(token) >= 4 and token in text:
            raise RuntimeError("Privacy guard blocked output: restricted token detected.")


def build_safe_result(
    *,
    query_name: str,
    raw_count: int,
    explanation: dict[str, Any],
    elapsed_ms: float,
) -> dict[str, Any]:
    """Assemble and privacy-validate a researcher-facing query result payload."""
    gated = apply_cohort_threshold(raw_count)
    payload: dict[str, Any] = {
        "query_name": query_name,
        "status": gated["status"],
        "count": gated["count"],
        "message": gated["message"],
        "privacy_threshold": MIN_COHORT_SIZE,
        "explanation": explanation,
        "elapsed_ms": round(elapsed_ms, 2),
    }
    assert_safe_research_output(payload)
    return payload
