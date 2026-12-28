"""Explicitly allowlisted REST API route handlers for CohortIQ Phase 3."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from cohortiq.api.report_service import (
    get_health_status,
    get_overview_payload,
    get_privacy_payload,
    get_quality_payload,
    get_verification_payload,
)
from cohortiq.api.responses import (
    error_response,
    released_research_response,
    suppressed_research_response,
)
from cohortiq.api.security import QUERY_TIMEOUT_SECONDS
from cohortiq.research.cohort import execute_cohort_query
from cohortiq.research.interpreter import interpret_question
from cohortiq.research.methodology import generate_methodology_from_dict
from cohortiq.research.models import CohortQuerySpec, QueryValidationError
from cohortiq.research.presets import PRESETS, get_preset
from cohortiq.research.reporting import (
    generate_research_report,
    validate_report_query_dict,
)
from cohortiq.resilience.runner import (
    SCENARIO_MAP,
    list_scenarios,
    run_all_scenarios,
    run_scenario,
)

# Explicit route -> allowed HTTP methods mapping.
ALLOWED_ROUTES: dict[str, tuple[str, ...]] = {
    "/": ("GET",),
    "/api/health": ("GET",),
    "/api/overview": ("GET",),
    "/api/presets": ("GET",),
    "/api/research/preset": ("POST",),
    "/api/research/query": ("POST",),
    "/api/research/interpret": ("POST",),
    "/api/research/methodology": ("POST",),
    "/api/research/report": ("POST",),
    "/api/quality": ("GET",),
    "/api/privacy": ("GET",),
    "/api/verification": ("GET",),
    "/api/resilience/scenarios": ("GET",),
    "/api/resilience/run": ("POST",),
}

PRESET_TITLES: dict[str, str] = {
    "mandatory": "Adult T2D Metformin Patients with Post-Initiation HbA1c > 5.7%",
    "type2_diabetes": "Type 2 Diabetes Cohort (SNOMED 44054006)",
    "metformin_patients": "Metformin-Exposed Cohort",
    "hba1c_gt_6_5": "HbA1c > 6.5% Cohort",
    "adult_metformin_hba1c_before": "Adult Metformin Patients with Pre-Initiation HbA1c > 5.7%",
}

ROOT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>CohortIQ Local Research API</title>
</head>
<body>
  <main>
    <h1>CohortIQ Local Research API</h1>
    <p>Status: ready (local loopback demonstration server).</p>
    <p>Available API endpoints: <code>/api/health</code>, <code>/api/overview</code>, <code>/api/presets</code>, <code>/api/research/preset</code>, <code>/api/research/query</code>, <code>/api/quality</code>, <code>/api/privacy</code>, <code>/api/verification</code>.</p>
  </main>
</body>
</html>
"""


def _safe_preset_definition(spec: CohortQuerySpec) -> dict[str, Any]:
    return {
        "diagnosis_code": spec.diagnosis_code,
        "medication_code": spec.medication_code,
        "medication_ingredient": spec.medication_ingredient,
        "lab_code": spec.lab_code,
        "lab_unit": spec.lab_unit,
        "lab_operator": spec.lab_operator,
        "lab_threshold": spec.lab_threshold,
        "min_age_at_med_start": spec.min_age_at_med_start,
        "max_age_at_med_start": spec.max_age_at_med_start,
        "temporal_relation": spec.temporal_relation,
    }


def handle_get_route(
    route: str,
    *,
    db_path: Path,
    reports_dir: Path,
) -> tuple[int, dict[str, Any]]:
    if route == "/api/health":
        return get_health_status(db_path)
    if route == "/api/overview":
        return get_overview_payload(db_path, reports_dir)
    if route == "/api/presets":
        items = [
            {
                "id": spec.name,
                "title": PRESET_TITLES.get(spec.name, spec.name),
                "description": spec.description,
                "query": _safe_preset_definition(spec),
            }
            for spec in PRESETS.values()
        ]
        return 200, {"status": "ok", "presets": items}
    if route == "/api/quality":
        return get_quality_payload(reports_dir)
    if route == "/api/privacy":
        return 200, get_privacy_payload()
    if route == "/api/verification":
        return get_verification_payload(db_path, reports_dir)
    if route == "/api/resilience/scenarios":
        return 200, {"status": "ok", "scenarios": list_scenarios()}
    return 404, error_response("NOT_FOUND", "Requested endpoint was not found.")


def _execute_spec_with_limits(
    *,
    db_path: Path,
    spec: CohortQuerySpec,
    query_semaphore: threading.Semaphore,
) -> tuple[int, dict[str, Any]]:
    acquired = query_semaphore.acquire(timeout=2.0)
    if not acquired:
        return 503, error_response("SERVER_BUSY", "Research query engine is currently busy.")
    try:
        raw_res = execute_cohort_query(
            db_path,
            spec,
            timeout_seconds=QUERY_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return 503, error_response("WAREHOUSE_UNAVAILABLE", "Warehouse database is unavailable.")
    except RuntimeError:
        return 500, error_response("QUERY_ERROR", "Unable to complete the requested research query.")
    finally:
        query_semaphore.release()

    if raw_res["status"] == "suppressed":
        return 200, suppressed_research_response()
    return 200, released_research_response(
        count=int(raw_res["count"]),
        explanation=str(raw_res["explanation"]["summary"]),
    )


def handle_post_route(
    route: str,
    body: dict[str, Any],
    *,
    db_path: Path,
    reports_dir: Path | None = None,
    query_semaphore: threading.Semaphore,
    resilience_semaphore: threading.Semaphore | None = None,
) -> tuple[int, dict[str, Any]]:
    if route == "/api/research/report":
        try:
            spec = validate_report_query_dict(body)
        except QueryValidationError:
            return 400, error_response(
                "INVALID_QUERY",
                "The supplied research query criteria are invalid for report generation.",
            )
        acquired = query_semaphore.acquire(timeout=2.0)
        if not acquired:
            return 503, error_response("SERVER_BUSY", "Research query engine is currently busy.")
        try:
            report_or_suppressed = generate_research_report(
                db_path=db_path,
                reports_dir=reports_dir if reports_dir is not None else Path("reports"),
                spec=spec,
                timeout_seconds=QUERY_TIMEOUT_SECONDS,
            )
        except FileNotFoundError:
            return 503, error_response("WAREHOUSE_UNAVAILABLE", "Warehouse database is unavailable.")
        except RuntimeError:
            return 500, error_response("QUERY_ERROR", "Unable to complete the requested research report.")
        finally:
            query_semaphore.release()
        return 200, report_or_suppressed
    if route == "/api/resilience/run":
        keys = set(body.keys())
        if keys == {"run_all"} and body.get("run_all") is True:
            mode = "all"
            scenario_id = None
        elif keys == {"scenario"} and isinstance(body.get("scenario"), str):
            candidate = body["scenario"].strip()
            if candidate not in SCENARIO_MAP:
                return 400, error_response("INVALID_SCENARIO", "The supplied resilience scenario identifier is invalid.")
            mode = "single"
            scenario_id = candidate
        else:
            return 400, error_response("INVALID_RESILIENCE_REQUEST", "Provide either a valid 'scenario' identifier or 'run_all': true.")

        sem = resilience_semaphore if resilience_semaphore is not None else threading.Semaphore(1)
        if not sem.acquire(timeout=2.0):
            return 503, error_response("SERVER_BUSY", "Resilience Lab is currently executing another isolated test.")
        try:
            if mode == "all":
                return 200, run_all_scenarios()
            assert scenario_id is not None
            return 200, {"status": "ok", "mode": "single", "result": run_scenario(scenario_id)}
        except Exception:
            return 500, error_response("RESILIENCE_ERROR", "Unable to complete the requested resilience scenario.")
        finally:
            sem.release()

    if route == "/api/research/methodology":
        try:
            guidance = generate_methodology_from_dict(body)
        except QueryValidationError:
            return 400, error_response(
                "INVALID_QUERY",
                "The supplied research query criteria are invalid for methodology guidance.",
            )
        return 200, guidance

    if route == "/api/research/interpret":
        if set(body.keys()) != {"question"} or not isinstance(body.get("question"), str):
            return 400, error_response(
                "INVALID_INTERPRET_REQUEST",
                "Provide a JSON object containing only a plain text 'question' string.",
            )
        interpreted = interpret_question(body["question"])
        safe_payload: dict[str, Any] = {
            "status": interpreted["status"],
            "interpreter_mode": interpreted["interpreter_mode"],
            "code": interpreted["code"],
            "message": interpreted["message"],
            "guidance": list(interpreted.get("guidance") or []),
            "query": interpreted["query"] if interpreted["status"] == "ready" else None,
            "criteria": list(interpreted.get("criteria") or []) if interpreted["status"] == "ready" else [],
            "explanation": interpreted["explanation"] if interpreted["status"] == "ready" else None,
        }
        status_code = 400 if safe_payload["status"] == "invalid" else 200
        return status_code, safe_payload

    if route == "/api/research/preset":
        if set(body.keys()) != {"preset"} or not isinstance(body.get("preset"), str):
            return 400, error_response("INVALID_PRESET", "The supplied preset request is invalid.")
        try:
            spec = get_preset(body["preset"])
        except KeyError:
            return 400, error_response("INVALID_PRESET", "The supplied preset identifier is invalid.")
        return _execute_spec_with_limits(
            db_path=db_path,
            spec=spec,
            query_semaphore=query_semaphore,
        )

    if route == "/api/research/query":
        try:
            spec = CohortQuerySpec.from_dict(body)
        except QueryValidationError:
            return 400, error_response("INVALID_QUERY", "The supplied research query is invalid.")
        return _execute_spec_with_limits(
            db_path=db_path,
            spec=spec,
            query_semaphore=query_semaphore,
        )

    return 404, error_response("NOT_FOUND", "Requested endpoint was not found.")
