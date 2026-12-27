"""Header, mandatory-field, date/timestamp, numeric, and schema validators.

All date/timestamp validation checks the COMPLETE source string before extracting
the literal calendar date (`YYYY-MM-DD`). Timestamps are NEVER converted to the
local Windows timezone.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

REQUIRED_HEADERS: dict[str, tuple[str, ...]] = {
    "patients": ("Id", "BIRTHDATE", "DEATHDATE", "GENDER", "RACE", "ETHNICITY", "MARITAL"),
    "conditions": ("START", "STOP", "PATIENT", "CODE", "DESCRIPTION"),
    "medications": ("START", "STOP", "PATIENT", "CODE", "DESCRIPTION"),
    "observations": ("DATE", "PATIENT", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"),
}

ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
ISO_DT_FULL_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ]"
    r"([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(\.\d+)?"
    r"(Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?$"
)


class SchemaValidationError(ValueError):
    """Raised when a required CSV file or header column is missing."""


def validate_headers(table_name: str, headers: list[str] | None) -> dict[str, int]:
    """Verify required columns exist and return `{column_name: column_index}`."""
    if not headers:
        raise SchemaValidationError(f"{table_name}.csv is empty or missing a header row.")
    col_map: dict[str, int] = {}
    for idx, col in enumerate(headers):
        cleaned = col.strip()
        if cleaned in col_map:
            raise SchemaValidationError(f"{table_name}.csv contains duplicate header: {cleaned}")
        col_map[cleaned] = idx

    required = REQUIRED_HEADERS[table_name]
    missing = [col for col in required if col not in col_map]
    if missing:
        raise SchemaValidationError(
            f"{table_name}.csv is missing required headers: {', '.join(missing)}"
        )
    return col_map


def parse_calendar_date(raw_value: str) -> tuple[str | None, str | None]:
    """Validate a complete ISO date or timestamp and return its literal `YYYY-MM-DD`.

    Returns `(normalized_date, error_code)`. Never shifts timestamps to local time.
    """
    trimmed = raw_value.strip()
    if trimmed == "":
        return None, "MISSING_DATE"

    date_match = ISO_DATE_RE.match(trimmed)
    if date_match:
        year, month, day = (int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3)))
        try:
            parsed = date(year, month, day)
            return parsed.isoformat(), None
        except ValueError:
            return None, "INVALID_CALENDAR_DATE"

    dt_match = ISO_DT_FULL_RE.match(trimmed)
    if dt_match:
        year, month, day = (int(dt_match.group(1)), int(dt_match.group(2)), int(dt_match.group(3)))
        hour, minute, second = (int(dt_match.group(4)), int(dt_match.group(5)), int(dt_match.group(6)))
        # Validate calendar date and full timestamp structure explicitly.
        try:
            parsed_d = date(year, month, day)
            _ = datetime(year, month, day, hour, minute, second)
        except ValueError:
            return None, "INVALID_CALENDAR_DATE"
        # Preserve the literal source calendar date (no timezone conversion).
        return parsed_d.isoformat(), None

    return None, "MALFORMED_DATE_FORMAT"


def parse_finite_decimal(raw_value: str) -> tuple[Decimal | None, str | None]:
    """Parse a finite decimal number without binary floating-point rounding drift."""
    trimmed = raw_value.strip()
    if trimmed == "":
        return None, "MISSING_VALUE"
    try:
        dec = Decimal(trimmed)
    except InvalidOperation:
        return None, "NON_NUMERIC_VALUE"
    if not dec.is_finite():
        return None, "NON_FINITE_VALUE"
    return dec, None


def parse_optional_int(raw_value: str) -> tuple[int | None, str | None]:
    """Parse an optional integer string cleanly."""
    trimmed = raw_value.strip()
    if trimmed == "":
        return None, None
    try:
        return int(trimmed), None
    except ValueError:
        return None, "INVALID_INTEGER"
