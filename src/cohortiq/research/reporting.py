"""Reproducible, privacy-guarded research report generator for CohortIQ Phase 5.4.

Guarantees:
- Executes the validated query through the existing privacy-guarded cohort engine
  (`execute_cohort_query`). Never trusts client-supplied counts, verification status,
  or methodology text.
- For cohorts below 10 (including 0), returns the exact canonical 3-key suppressed
  response — NO report document, NO fingerprint, NO timestamp, NO verification metadata.
- For released cohorts (>= 10), builds an allowlisted structured report containing:
  identification, canonical query fingerprint, approved research objective, cohort
  definition, aggregate finding, deterministic methodology guidance, accurately scoped
  verification status, privacy safeguards, and reproducibility metadata.
- Never embeds raw patient records, patient identifiers, pseudonyms, HMAC keys,
  raw SQL, original free-text questions, or personal filesystem paths.
- Never persists generated reports on the server.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cohortiq.api.report_service import (
    _get_latest_pipeline_run,
    _summarize_verification,
)
from cohortiq.api.responses import suppressed_research_response
from cohortiq.research.cohort import execute_cohort_query
from cohortiq.research.methodology import (
    METHODOLOGY_ALLOWED_KEYS,
    generate_methodology_guidance,
)
from cohortiq.research.models import CohortQuerySpec, QueryValidationError
from cohortiq.research.presets import get_preset
from cohortiq.research.privacy_guard import (
    MIN_COHORT_SIZE,
    assert_safe_research_output,
)
from cohortiq.research.query_builder import (
    APPROVED_DIAGNOSIS_LABELS,
    APPROVED_INGREDIENT_LABELS,
    APPROVED_LAB_LABELS,
    APPROVED_MEDICATION_CODE_LABELS,
    APPROVED_UNIT_LABELS,
    build_cohort_explanation,
)

REPORT_SCHEMA_VERSION = "1.0.0"
CANONICAL_QUERY_FIELDS: tuple[str, ...] = (
    "diagnosis_code",
    "medication_code",
    "medication_ingredient",
    "min_age_at_med_start",
    "max_age_at_med_start",
    "lab_code",
    "lab_unit",
    "lab_operator",
    "lab_threshold",
    "temporal_relation",
)


def validate_report_query_dict(raw: dict[str, Any]) -> CohortQuerySpec:
    """Strictly validate report request body (no free-text metadata or extra keys)."""
    if not isinstance(raw, dict):
        raise QueryValidationError("Report request must be a JSON object.")

    extra_free_text = sorted(k for k in raw.keys() if k in ("name", "description"))
    if extra_free_text:
        raise QueryValidationError("Free-text metadata fields are not permitted for report generation.")

    unknown = sorted(k for k in raw.keys() if k not in METHODOLOGY_ALLOWED_KEYS)
    if unknown:
        CohortQuerySpec.from_dict(raw)
        raise QueryValidationError("Unsupported fields supplied to report endpoint.")

    return CohortQuerySpec.from_dict(raw)


def canonicalize_query_spec(spec: CohortQuerySpec) -> dict[str, Any]:
    """Return deterministic dict of validated non-null clinical query fields."""
    canonical: dict[str, Any] = {}
    for field in CANONICAL_QUERY_FIELDS:
        val = getattr(spec, field)
        if val is not None:
            canonical[field] = val
    return canonical


def compute_query_fingerprint(canonical_query: dict[str, Any]) -> str:
    """Compute a stable SHA-256 fingerprint of canonical validated query criteria.

    Contains no patient identifiers, secrets, timestamps, or cohort membership info.
    """
    payload = json.dumps(canonical_query, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return f"qfp_{digest}"


def is_canonical_mandatory_query(spec: CohortQuerySpec) -> bool:
    """Return True only when spec matches the canonical mandatory research preset."""
    return canonicalize_query_spec(spec) == canonicalize_query_spec(get_preset("mandatory"))


def _build_safe_cohort_definition(spec: CohortQuerySpec) -> list[dict[str, str]]:
    """Build structured criteria rows using approved clinical labels only."""
    rows: list[dict[str, str]] = []
    if spec.diagnosis_code is not None:
        diag_label = APPROVED_DIAGNOSIS_LABELS.get(spec.diagnosis_code, "specified diagnosis code")
        rows.append(
            {
                "domain": "Diagnosis",
                "criterion": diag_label,
                "rule": "Recorded on any calendar date",
            }
        )
    if spec.medication_code is not None and spec.medication_ingredient is not None:
        m_code = APPROVED_MEDICATION_CODE_LABELS.get(spec.medication_code, "specified medication code")
        m_ing = APPROVED_INGREDIENT_LABELS.get(spec.medication_ingredient, "specified generic ingredient")
        rows.append(
            {
                "domain": "Medication",
                "criterion": f"{m_code}; {m_ing}",
                "rule": "Normalized prescription exposure",
            }
        )
    elif spec.medication_ingredient is not None:
        m_ing = APPROVED_INGREDIENT_LABELS.get(spec.medication_ingredient, "specified generic ingredient")
        rows.append(
            {
                "domain": "Medication",
                "criterion": m_ing,
                "rule": "Normalized prescription exposure",
            }
        )
    elif spec.medication_code is not None:
        m_code = APPROVED_MEDICATION_CODE_LABELS.get(spec.medication_code, "specified medication code")
        rows.append(
            {
                "domain": "Medication",
                "criterion": m_code,
                "rule": "Recorded prescription code",
            }
        )

    if spec.min_age_at_med_start is not None or spec.max_age_at_med_start is not None:
        if spec.min_age_at_med_start is not None and spec.max_age_at_med_start is not None:
            age_text = f"{spec.min_age_at_med_start} to {spec.max_age_at_med_start} years (inclusive)"
        elif spec.min_age_at_med_start is not None:
            age_text = f">= {spec.min_age_at_med_start} years (inclusive)"
        else:
            age_text = f"<= {spec.max_age_at_med_start} years (inclusive)"
        rows.append(
            {
                "domain": "Age",
                "criterion": age_text,
                "rule": "Exact calendar age on earliest valid medication START date (March 1 leap-day policy)",
            }
        )

    if spec.lab_code is not None:
        lab_lbl = APPROVED_LAB_LABELS.get(spec.lab_code, "specified observation code")
        unit_txt = (
            spec.lab_unit
            if spec.lab_unit in APPROVED_UNIT_LABELS
            else ("specified standardized unit" if spec.lab_unit else "any standardized unit")
        )
        thr_txt = (
            f"{spec.lab_operator} {spec.lab_threshold}"
            if spec.lab_operator is not None and spec.lab_threshold is not None
            else "any numeric value"
        )
        rows.append(
            {
                "domain": "Laboratory / Observation",
                "criterion": f"{lab_lbl} ({unit_txt})",
                "rule": f"At least one numeric observation meeting {thr_txt}",
            }
        )

    if spec.has_medication_filter and spec.lab_code is not None:
        t_map = {
            "after": "Strictly after earliest medication START calendar date (same-day excluded)",
            "before": "Strictly before earliest medication START calendar date (same-day excluded)",
            "any": "Any calendar date relative to medication START",
        }
        rows.append(
            {
                "domain": "Temporal Relationship",
                "criterion": spec.temporal_relation or "any",
                "rule": t_map.get(spec.temporal_relation or "any", t_map["any"]),
            }
        )

    rows.append(
        {
            "domain": "Counting Method",
            "criterion": "Distinct eligible patients",
            "rule": "COUNT(DISTINCT patient_key) via EXISTS (no event-row double counting)",
        }
    )
    return rows


def _build_verification_section(
    spec: CohortQuerySpec,
    reports_dir: Path,
    *,
    current_run_id: str | None,
) -> dict[str, Any]:
    if not is_canonical_mandatory_query(spec):
        return {
            "scope": "custom_query",
            "status": "not_available",
            "independent_verification_available": False,
            "eligible_sets_agree": None,
            "message": (
                "Executed using the validated research engine. Independent raw-CSV verification "
                "is not available for this specific query."
            ),
        }

    summary = _summarize_verification(reports_dir, current_run_id=current_run_id)
    is_current = summary.get("report_status") == "current"
    agree = summary.get("agreement", {}).get("eligible_sets_agree") is True
    if is_current and agree:
        return {
            "scope": "mandatory_canonical",
            "status": "verified_current",
            "independent_verification_available": True,
            "eligible_sets_agree": True,
            "message": (
                "Independent raw-CSV verification is linked to the current warehouse run and "
                "confirmed exact eligible patient-set agreement for this canonical mandatory query."
            ),
        }

    return {
        "scope": "mandatory_canonical",
        "status": "historical_or_unverified",
        "independent_verification_available": False,
        "eligible_sets_agree": None,
        "message": (
            "Independent raw-CSV verification for this canonical mandatory query is missing, "
            "unconfirmed, or not linked to the current warehouse run."
        ),
    }


def _safe_reproducibility_query(canonical_query: dict[str, Any]) -> dict[str, Any]:
    """Return canonical query dictionary with unrecognized custom strings masked."""
    masked = dict(canonical_query)
    if "diagnosis_code" in masked and masked["diagnosis_code"] not in APPROVED_DIAGNOSIS_LABELS:
        masked["diagnosis_code"] = "<custom>"
    if "medication_code" in masked and masked["medication_code"] not in APPROVED_MEDICATION_CODE_LABELS:
        masked["medication_code"] = "<custom>"
    if "medication_ingredient" in masked and masked["medication_ingredient"] not in APPROVED_INGREDIENT_LABELS:
        masked["medication_ingredient"] = "<custom>"
    if "lab_code" in masked and masked["lab_code"] not in APPROVED_LAB_LABELS:
        masked["lab_code"] = "<custom>"
    if "lab_unit" in masked and masked["lab_unit"] not in APPROVED_UNIT_LABELS:
        masked["lab_unit"] = "<custom>"
    return masked


def generate_research_report(
    db_path: Path,
    reports_dir: Path,
    spec: CohortQuerySpec,
    *,
    timeout_seconds: float | None = 5.0,
) -> dict[str, Any]:
    """Execute a validated query through the privacy guard and return a report or suppression.

    Returns the exact canonical 3-key suppressed response when count < 10.
    """
    exec_res = execute_cohort_query(
        db_path,
        spec,
        timeout_seconds=timeout_seconds,
    )
    if exec_res["status"] == "suppressed":
        return suppressed_research_response()

    count = int(exec_res["count"])
    if count < MIN_COHORT_SIZE:
        return suppressed_research_response()

    run = _get_latest_pipeline_run(db_path)
    run_id = run["run_id"] if run and "run_id" in run else None
    schema_version = run["schema_version"] if run and "schema_version" in run else None

    canonical = canonicalize_query_spec(spec)
    fingerprint = compute_query_fingerprint(canonical)
    explanation = build_cohort_explanation(spec)
    methodology = generate_methodology_guidance(spec)
    verification = _build_verification_section(spec, reports_dir, current_run_id=run_id)
    now_utc = datetime.now(timezone.utc).isoformat()

    report: dict[str, Any] = {
        "status": "released",
        "report_metadata": {
            "platform": "CohortIQ",
            "report_schema_version": REPORT_SCHEMA_VERSION,
            "generated_at_utc": now_utc,
            "warehouse_run_id": run_id,
            "warehouse_schema_version": schema_version,
            "query_fingerprint": fingerprint,
            "dataset_notice": (
                "Generated from synthetic clinical data in a local hackathon warehouse — "
                "not real patient records and not intended for clinical decision-making."
            ),
        },
        "research_objective": explanation["summary"],
        "cohort_definition": _build_safe_cohort_definition(spec),
        "research_finding": {
            "count": count,
            "unit": "Distinct eligible patients",
            "interpretation": (
                f"Across the normalized warehouse run, {count} distinct eligible patients met "
                "all validated cohort criteria. No patient lists, subgroup breakdowns, or "
                "inferred percentages are disclosed."
            ),
        },
        "methodology": methodology,
        "verification": verification,
        "privacy_safeguards": {
            "minimum_cohort_size": MIN_COHORT_SIZE,
            "aggregate_only": True,
            "patient_level_export_allowed": False,
            "controls": [
                f"Minimum cohort disclosure threshold k = {MIN_COHORT_SIZE}; counts 0 through 9 return an identical generic suppressed response.",
                "Aggregate-only output — no patient IDs, pseudonyms, raw observations, or original free-text questions.",
                "Generated on demand and not persisted on the server.",
            ],
            "limitations": [
                "Threshold suppression alone does not prevent repeated-query differencing attacks across overlapping cohorts.",
                "HTTP response timing side channels are not padded on this local demonstration server.",
                "Local loopback hackathon demonstration only — does NOT claim HIPAA, GDPR, or production healthcare compliance.",
            ],
        },
        "reproducibility": {
            "canonical_query": _safe_reproducibility_query(canonical),
            "query_fingerprint": fingerprint,
            "warehouse_run_id": run_id,
            "warehouse_schema_version": schema_version,
            "note": (
                "Reproducing this result requires the corresponding authorized dataset, "
                "pipeline configuration, and warehouse schema version. Raw data, HMAC secrets, "
                "SQL statements, and internal patient sets are intentionally excluded."
            ),
        },
    }
    assert_safe_research_output(report)
    return report
