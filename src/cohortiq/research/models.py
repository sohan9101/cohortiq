"""Validated query specification models for CohortIQ Phase 2."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

# Strictly allowlisted comparison operators (never interpolated from raw input).
ALLOWED_OPERATORS: dict[str, str] = {
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
    "=": "=",
}

ALLOWED_TEMPORAL_RELATIONS: frozenset[str] = frozenset({"after", "before", "any"})

# Allowed keys in custom JSON query specifications.
ALLOWED_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "description",
        "diagnosis_code",
        "medication_code",
        "medication_ingredient",
        "lab_code",
        "lab_unit",
        "lab_operator",
        "lab_threshold",
        "min_age_at_med_start",
        "max_age_at_med_start",
        "temporal_relation",
    }
)

# Explicit individual-targeting / unsafe keys rejected with clear messages.
FORBIDDEN_FILTER_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "patient_id",
        "patient_key",
        "patient",
        "ssn",
        "drivers",
        "passport",
        "name",
        "first",
        "last",
        "first_name",
        "last_name",
        "maiden",
        "birth_date",
        "birthdate",
        "dob",
        "death_date",
        "deathdate",
        "address",
        "city",
        "county",
        "zip",
        "lat",
        "lon",
        "encounter",
        "payer",
        "sql",
        "query",
        "where",
        "raw_sql",
    }
)

SAFE_CODE_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
SAFE_INGREDIENT_RE = re.compile(r"^[A-Za-z0-9 /._\-]{1,80}$")
SAFE_UNIT_RE = re.compile(r"^[A-Za-z0-9%/_.\-{}\[\]]{1,40}$")


class QueryValidationError(ValueError):
    """Raised when a researcher query configuration is invalid or unsafe."""


def _clean_optional_str(value: Any, field_name: str, pattern: re.Pattern[str]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise QueryValidationError(f"Field '{field_name}' must be a string.")
    trimmed = value.strip()
    if trimmed == "":
        return None
    if not pattern.match(trimmed):
        raise QueryValidationError(
            f"Field '{field_name}' contains unsupported characters or exceeds length limits."
        )
    return trimmed


@dataclass(frozen=True)
class CohortQuerySpec:
    """Validated, parameterized specification for a distinct-patient cohort count."""

    name: str = "custom"
    description: str = ""
    diagnosis_code: str | None = None
    medication_code: str | None = None
    medication_ingredient: str | None = None
    lab_code: str | None = None
    lab_unit: str | None = None
    lab_operator: str | None = None
    lab_threshold: float | None = None
    min_age_at_med_start: int | None = None
    max_age_at_med_start: int | None = None
    temporal_relation: str | None = None

    def __post_init__(self) -> None:
        diag = _clean_optional_str(self.diagnosis_code, "diagnosis_code", SAFE_CODE_RE)
        med_code = _clean_optional_str(self.medication_code, "medication_code", SAFE_CODE_RE)
        med_ing = _clean_optional_str(
            self.medication_ingredient, "medication_ingredient", SAFE_INGREDIENT_RE
        )
        lab_code = _clean_optional_str(self.lab_code, "lab_code", SAFE_CODE_RE)
        lab_unit = _clean_optional_str(self.lab_unit, "lab_unit", SAFE_UNIT_RE)

        object.__setattr__(self, "diagnosis_code", diag)
        object.__setattr__(self, "medication_code", med_code)
        object.__setattr__(self, "medication_ingredient", med_ing.lower() if med_ing else None)
        object.__setattr__(self, "lab_code", lab_code)
        object.__setattr__(self, "lab_unit", lab_unit)

        has_diag = diag is not None
        has_med = med_code is not None or med_ing is not None
        has_lab = lab_code is not None

        if not (has_diag or has_med or has_lab):
            raise QueryValidationError(
                "Query must specify at least one criterion: diagnosis_code, medication_code/"
                "medication_ingredient, or lab_code."
            )

        # Validate operator strictly against allowlist.
        op_raw = self.lab_operator
        if op_raw is not None:
            if not isinstance(op_raw, str) or op_raw.strip() not in ALLOWED_OPERATORS:
                raise QueryValidationError(
                    "Invalid lab_operator. Allowed operators: >, >=, <, <=, =."
                )
            op_clean: str | None = ALLOWED_OPERATORS[op_raw.strip()]
            object.__setattr__(self, "lab_operator", op_clean)
        else:
            op_clean = None

        # Validate lab threshold.
        thr = self.lab_threshold
        if thr is not None:
            if isinstance(thr, bool) or not isinstance(thr, (int, float)):
                raise QueryValidationError("Field 'lab_threshold' must be a finite number.")
            thr_f = float(thr)
            if not math.isfinite(thr_f):
                raise QueryValidationError("Field 'lab_threshold' must be finite.")
            object.__setattr__(self, "lab_threshold", thr_f)
        else:
            thr_f = None

        # Require coherent lab sub-criteria.
        if (lab_unit is not None or op_clean is not None or thr_f is not None) and not has_lab:
            raise QueryValidationError(
                "lab_code is required when lab_unit, lab_operator, or lab_threshold is specified."
            )
        if (op_clean is not None) != (thr_f is not None):
            raise QueryValidationError(
                "lab_operator and lab_threshold must be supplied together."
            )

        # Validate ages.
        for field_name, val in (
            ("min_age_at_med_start", self.min_age_at_med_start),
            ("max_age_at_med_start", self.max_age_at_med_start),
        ):
            if val is not None:
                if isinstance(val, bool) or not isinstance(val, int) or val < 0 or val > 150:
                    raise QueryValidationError(
                        f"Field '{field_name}' must be an integer between 0 and 150."
                    )

        if (
            self.min_age_at_med_start is not None
            and self.max_age_at_med_start is not None
            and self.min_age_at_med_start > self.max_age_at_med_start
        ):
            raise QueryValidationError(
                "min_age_at_med_start cannot be greater than max_age_at_med_start."
            )

        if (
            self.min_age_at_med_start is not None or self.max_age_at_med_start is not None
        ) and not has_med:
            raise QueryValidationError(
                "A medication criterion (medication_code or medication_ingredient) is required "
                "when age-at-medication-start filters are supplied."
            )

        # Validate temporal relationship.
        temp = self.temporal_relation
        if temp is not None:
            if not isinstance(temp, str) or temp.strip().lower() not in ALLOWED_TEMPORAL_RELATIONS:
                raise QueryValidationError(
                    "Invalid temporal_relation. Allowed values: after, before, any."
                )
            temp_clean: str | None = temp.strip().lower()
            object.__setattr__(self, "temporal_relation", temp_clean)
            if temp_clean in ("after", "before"):
                if not has_med or not has_lab:
                    raise QueryValidationError(
                        "Medication-relative temporal_relation ('after' or 'before') requires "
                        "both a medication criterion and lab_code."
                    )
        elif has_med and has_lab:
            object.__setattr__(self, "temporal_relation", "any")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CohortQuerySpec:
        """Build a validated query specification from untrusted JSON/dict input."""
        if not isinstance(raw, dict):
            raise QueryValidationError("Query specification must be a JSON object.")

        lower_keys = {str(k).strip().lower(): k for k in raw.keys()}
        forbidden_hits = sorted(set(lower_keys.keys()) & FORBIDDEN_FILTER_KEYS)
        if forbidden_hits:
            raise QueryValidationError(
                "Individual-targeting or raw SQL filters are prohibited: "
                + ", ".join(forbidden_hits)
            )

        unknown_hits = sorted(k for k in raw.keys() if k not in ALLOWED_QUERY_KEYS)
        if unknown_hits:
            raise QueryValidationError(
                "Unsupported query fields: " + ", ".join(str(k) for k in unknown_hits)
            )

        return cls(**raw)

    @property
    def has_medication_filter(self) -> bool:
        return self.medication_code is not None or self.medication_ingredient is not None

    @property
    def has_age_filter(self) -> bool:
        return self.min_age_at_med_start is not None or self.max_age_at_med_start is not None
