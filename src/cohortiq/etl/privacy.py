"""Privacy, pseudonymization, column allowlisting, and report safety guards.

IMPORTANT: Pseudonymization (keyed HMAC-SHA256) replaces direct patient identifiers
with stable, non-reversible tokens inside the local warehouse. It is NOT equivalent
to complete anonymization: quasi-identifiers (e.g., birth_date, demographic tuples,
and longitudinal clinical histories) still carry re-identification risk if released
at the individual level. Public reports and future researcher APIs must expose
aggregate statistics only.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

from cohortiq.config import PROJECT_ROOT

DEFAULT_KEY_ENV_VAR = "COHORTIQ_HMAC_KEY"
DEFAULT_KEY_PATH = PROJECT_ROOT / "data" / "secrets" / "cohortiq_hmac.key"

# Explicit warehouse allowlists — only these source columns are read/mapped.
PATIENT_ALLOWED_COLUMNS: frozenset[str] = frozenset(
    {"Id", "BIRTHDATE", "DEATHDATE", "GENDER", "RACE", "ETHNICITY", "MARITAL"}
)
CONDITION_ALLOWED_COLUMNS: frozenset[str] = frozenset(
    {"START", "STOP", "PATIENT", "CODE", "DESCRIPTION"}
)
MEDICATION_ALLOWED_COLUMNS: frozenset[str] = frozenset(
    {"START", "STOP", "PATIENT", "CODE", "DESCRIPTION", "DISPENSES", "REASONCODE", "REASONDESCRIPTION"}
)
OBSERVATION_ALLOWED_COLUMNS: frozenset[str] = frozenset(
    {"DATE", "PATIENT", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"}
)

# Direct/unnecessary identifiers excluded from the analytical warehouse.
EXCLUDED_SOURCE_FIELDS: dict[str, tuple[str, ...]] = {
    "patients": (
        "Id (pseudonymized)",
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "BIRTHPLACE",
        "ADDRESS",
        "CITY",
        "STATE",
        "COUNTY",
        "ZIP",
        "LAT",
        "LON",
        "HEALTHCARE_EXPENSES",
        "HEALTHCARE_COVERAGE",
    ),
    "conditions": ("PATIENT (pseudonymized)", "ENCOUNTER"),
    "medications": (
        "PATIENT (pseudonymized)",
        "PAYER",
        "ENCOUNTER",
        "BASE_COST",
        "PAYER_COVERAGE",
        "TOTALCOST",
    ),
    "observations": ("PATIENT (pseudonymized)", "ENCOUNTER"),
}

# Safe allowlisted categorical values for text observations.
# Any text observation code or value not listed here is redacted to NULL and audited.
SAFE_TEXT_OBSERVATION_VALUES: dict[str, frozenset[str]] = {
    "72166-2": frozenset({"Never smoker", "Former smoker", "Current every day smoker", "Current some day smoker", "Unknown if ever smoked"}),
    "5767-9": frozenset({"Cloudy urine (finding)", "Clear urine (finding)", "Urine smell ammoniacal (finding)", "Foul smelling urine (finding)"}),
    "32167-9": frozenset({"Translucent (qualifier value)", "Cloudy urine (finding)", "Clear (qualifier value)"}),
    "5778-6": frozenset({"Brown color (qualifier value)", "Reddish color urine", "Yellow color (qualifier value)"}),
    "25428-4": frozenset({"Urine glucose test = ++ (finding)", "Urine glucose test = + (finding)", "Urine glucose test = negative (finding)"}),
    "5770-3": frozenset({"Finding of bilirubin in urine (finding)", "No bilirubin in urine (finding)"}),
    "2514-8": frozenset({"Urine ketone test = trace (finding)", "Urine ketone test = + (finding)", "Urine ketone test = ++ (finding)", "Urine ketone test = +++ (finding)", "Urine ketone test = negative (finding)"}),
    "20454-5": frozenset({"Urine protein test = + (finding)", "Urine protein test = ++ (finding)", "Urine protein test = +++ (finding)", "Urine protein test = negative (finding)"}),
    "5802-4": frozenset({"Urine nitrite negative (finding)", "Urine nitrite positive (finding)"}),
    "5794-3": frozenset({"Urine blood test = negative (finding)", "Blood in urine (finding)"}),
    "5799-2": frozenset({"Urine leukocyte test negative (finding)", "Urine leukocyte test positive (finding)"}),
    "88020-3": frozenset({"Class I", "Class II", "Class III", "Class IV"}),
    "88021-1": frozenset({
        "Objective evidence of minimal cardiovascular disease",
        "Objective evidence of moderately severe cardiovascular disease",
        "Objective evidence of severe cardiovascular disease",
    }),
    "88040-1": frozenset({"Improving (qualifier value)", "Worsening (qualifier value)", "Stable (qualifier value)"}),
    "21905-5": frozenset({"T1 category (finding)", "T2 category (finding)", "T3 category (finding)", "T4 category (finding)"}),
    "21906-3": frozenset({"N0 category (finding)", "N1 category (finding)", "N2 category (finding)", "N3 category (finding)"}),
    "21907-1": frozenset({"M0 category (finding)", "M1 category (finding)"}),
    "21908-9": frozenset({
        "Stage 1 (qualifier value)", "Stage 1A (qualifier value)", "Stage 1B (qualifier value)",
        "Stage 2 (qualifier value)", "Stage 2A (qualifier value)", "Stage 2B (qualifier value)",
        "Stage 3 (qualifier value)", "Stage 3A (qualifier value)", "Stage 3B (qualifier value)", "Stage 3C (qualifier value)",
        "Stage 4 (qualifier value)",
    }),
    "85318-4": frozenset({"less than 1.8", "greater than 2.2"}),
    "85319-2": frozenset({"Negative (qualifier value)", "Positive (qualifier value)"}),
    "85337-4": frozenset({"Negative (qualifier value)", "Positive (qualifier value)"}),
    "85339-0": frozenset({"Negative (qualifier value)", "Positive (qualifier value)"}),
    "59557-9": frozenset({"Treatment changed (situation)", "Treatment unchanged (situation)"}),
    "44667-4": frozenset({"None (qualifier value)"}),
    "10480-2": frozenset({"Positive (qualifier value)", "Negative (qualifier value)"}),
    "417181009": frozenset({"Positive (qualifier value)", "Negative (qualifier value)"}),
    "21924-6": frozenset({"Positive (qualifier value)", "Negative (qualifier value)"}),
}

UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PSEUDONYM_PATTERN = re.compile(r"\b(?:pt|en|py)_[0-9a-f]{64}\b")


class Pseudonymizer:
    """Stable, domain-separated HMAC-SHA256 pseudonym generator.

    The secret key is loaded from `COHORTIQ_HMAC_KEY` or an ignored local key file
    (auto-generated once via `secrets.token_bytes(32)` if absent). The secret is
    never printed, logged, or stored in the database.
    """

    def __init__(self, key_bytes: bytes, source_label: str) -> None:
        if len(key_bytes) < 16:
            raise ValueError("HMAC key must be at least 16 bytes.")
        self._key = key_bytes
        self.source_label = source_label
        self._cache: dict[tuple[str, str], str] = {}

    @classmethod
    def from_env_or_file(
        cls,
        key_path: Path | None = None,
        env_var: str = DEFAULT_KEY_ENV_VAR,
    ) -> Pseudonymizer:
        env_val = os.environ.get(env_var, "").strip()
        if env_val:
            try:
                key_bytes = bytes.fromhex(env_val)
                if len(key_bytes) < 16:
                    key_bytes = env_val.encode("utf-8")
            except ValueError:
                key_bytes = env_val.encode("utf-8")
            return cls(key_bytes=key_bytes, source_label="env")

        resolved_path = key_path or DEFAULT_KEY_PATH
        if resolved_path.exists():
            raw_hex = resolved_path.read_text(encoding="utf-8").strip()
            key_bytes = bytes.fromhex(raw_hex)
            return cls(key_bytes=key_bytes, source_label="local_key_file")

        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        key_bytes = secrets.token_bytes(32)
        resolved_path.write_text(key_bytes.hex(), encoding="utf-8")
        try:
            os.chmod(resolved_path, 0o600)
        except OSError:
            pass
        return cls(key_bytes=key_bytes, source_label="generated_local_key_file")

    def pseudonymize(self, raw_identifier: str, domain: str = "patient") -> str:
        """Return a stable domain-separated HMAC-SHA256 pseudonym token."""
        cleaned = raw_identifier.strip()
        if not cleaned:
            raise ValueError("Cannot pseudonymize an empty identifier.")
        prefix_map = {"patient": "pt", "encounter": "en", "payer": "py"}
        prefix = prefix_map.get(domain, re.sub(r"[^a-z0-9]", "", domain.lower())[:4] or "id")
        cache_key = (domain, cleaned)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached
        msg = f"cohortiq:v1:{domain}:{cleaned}".encode("utf-8")
        digest = hmac.new(self._key, msg, hashlib.sha256).hexdigest()
        token = f"{prefix}_{digest}"
        # Cache bounded to avoid unbounded growth if used for high-cardinality domains.
        if domain == "patient" and len(self._cache) < 250_000:
            self._cache[cache_key] = token
        return token


def filter_text_observation_value(code: str, raw_value: str) -> tuple[str | None, bool]:
    """Return `(safe_value, was_redacted)` using the explicit categorical allowlist."""
    cleaned = raw_value.strip()
    if cleaned == "":
        return None, False
    allowed = SAFE_TEXT_OBSERVATION_VALUES.get(code)
    if allowed is not None and cleaned in allowed:
        return cleaned, False
    return None, True


def assert_privacy_safe_report(text: str) -> None:
    """Abort export if a public aggregate report contains UUIDs, SSNs, or pseudonyms."""
    if UUID_PATTERN.search(text):
        raise RuntimeError("Privacy guard triggered: UUID-like identifier detected in report.")
    if SSN_PATTERN.search(text):
        raise RuntimeError("Privacy guard triggered: SSN-like pattern detected in report.")
    if PSEUDONYM_PATTERN.search(text):
        raise RuntimeError("Privacy guard triggered: pseudonymous token detected in report.")
