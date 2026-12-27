"""Parameterized SQLite SQL query builder and safe cohort explanation generator.

All user-provided values are bound via `?` parameters. Operators come solely from
`ALLOWED_OPERATORS`. No arbitrary SQL expressions or individual-targeting filters
are ever interpolated.
"""

from __future__ import annotations

from typing import Any

from cohortiq.research.models import ALLOWED_OPERATORS, CohortQuerySpec
from cohortiq.research.privacy_guard import MIN_COHORT_SIZE

# Calendar-aware exact age expression (NO /365 or /365.25 approximation).
# Leap-day policy (March 1 rule): a patient born on YYYY-02-29 reaches the next
# integer age on March 1 in non-leap years ('02-28' < '02-29' -> age-1;
# '03-01' >= '02-29' -> age), and on Feb 29 in leap years.
EXACT_AGE_SQL = """(
    CAST(SUBSTR({event_date}, 1, 4) AS INTEGER)
    - CAST(SUBSTR({birth_date}, 1, 4) AS INTEGER)
    - CASE
        WHEN SUBSTR({event_date}, 6, 5) < SUBSTR({birth_date}, 6, 5) THEN 1
        ELSE 0
      END
)"""


def _build_base_eligible_cte(spec: CohortQuerySpec) -> tuple[str, list[Any], str]:
    """Build parameterized CTEs yielding `eligible_patients(patient_key)`."""
    ctes: list[str] = []
    params: list[Any] = []
    anchor_cte: str

    if spec.diagnosis_code is not None:
        ctes.append(
            """diag_patients AS (
    SELECT DISTINCT c.patient_key
    FROM conditions c
    WHERE c.code = ?
)"""
        )
        params.append(spec.diagnosis_code)

    if spec.has_medication_filter:
        med_where: list[str] = []
        if spec.medication_code is not None:
            med_where.append("m.code = ?")
            params.append(spec.medication_code)
        if spec.medication_ingredient is not None:
            if spec.medication_ingredient == "metformin":
                # Uses the normalized warehouse column (includes validated combo products).
                med_where.append("m.is_metformin = 1")
            else:
                med_where.append("LOWER(COALESCE(m.generic_name, '')) = ?")
                params.append(spec.medication_ingredient)

        # Compute earliest valid START date across ALL matching medication rows BEFORE age filter.
        ctes.append(
            f"""first_med AS (
    SELECT
        m.patient_key,
        MIN(m.start_date) AS first_med_date
    FROM medications m
    WHERE {' AND '.join(med_where)}
    GROUP BY m.patient_key
)"""
        )

        # Assemble cohort anchored on first_med (optionally intersected with diagnosis and age).
        cohort_joins: list[str] = []
        cohort_where: list[str] = []
        if spec.diagnosis_code is not None:
            cohort_joins.append("INNER JOIN diag_patients dp ON dp.patient_key = fm.patient_key")
        if spec.has_age_filter:
            cohort_joins.append("INNER JOIN patients p ON p.patient_key = fm.patient_key")
            age_expr = EXACT_AGE_SQL.format(
                event_date="fm.first_med_date",
                birth_date="p.birth_date",
            )
            if spec.min_age_at_med_start is not None:
                cohort_where.append(f"{age_expr} >= ?")
                params.append(spec.min_age_at_med_start)
            if spec.max_age_at_med_start is not None:
                cohort_where.append(f"{age_expr} <= ?")
                params.append(spec.max_age_at_med_start)

        join_sql = ("\n    " + "\n    ".join(cohort_joins)) if cohort_joins else ""
        where_sql = ("\n    WHERE " + " AND ".join(cohort_where)) if cohort_where else ""
        ctes.append(
            f"""med_cohort AS (
    SELECT fm.patient_key, fm.first_med_date
    FROM first_med fm{join_sql}{where_sql}
)"""
        )
        anchor_cte = "med_cohort"
    elif spec.diagnosis_code is not None:
        anchor_cte = "diag_patients"
    else:
        # Lab-only query.
        lab_where, lab_params = _build_lab_predicates(spec, alias="o", med_date_col=None)
        ctes.append(
            f"""lab_patients AS (
    SELECT DISTINCT o.patient_key
    FROM observations o
    WHERE {' AND '.join(lab_where)}
)"""
        )
        params.extend(lab_params)
        return "WITH\n" + ",\n".join(ctes), params, "lab_patients"

    if spec.lab_code is not None:
        med_date_col = "b.first_med_date" if spec.has_medication_filter else None
        lab_where, lab_params = _build_lab_predicates(spec, alias="o", med_date_col=med_date_col)
        # Use EXISTS to prevent row multiplication when patients have multiple qualifying labs.
        ctes.append(
            f"""eligible_patients AS (
    SELECT DISTINCT b.patient_key
    FROM {anchor_cte} b
    WHERE EXISTS (
        SELECT 1
        FROM observations o
        WHERE o.patient_key = b.patient_key
          AND {' AND '.join(lab_where)}
    )
)"""
        )
        params.extend(lab_params)
        return "WITH\n" + ",\n".join(ctes), params, "eligible_patients"

    return "WITH\n" + ",\n".join(ctes), params, anchor_cte


def _build_lab_predicates(
    spec: CohortQuerySpec,
    *,
    alias: str,
    med_date_col: str | None,
) -> tuple[list[str], list[Any]]:
    preds: list[str] = [f"{alias}.code = ?", f"{alias}.observation_type = 'numeric'"]
    params: list[Any] = [spec.lab_code]

    if spec.lab_unit is not None:
        preds.append(f"{alias}.unit_standardized = ?")
        params.append(spec.lab_unit)
    if spec.lab_operator is not None and spec.lab_threshold is not None:
        safe_op = ALLOWED_OPERATORS[spec.lab_operator]
        preds.append(f"{alias}.value_numeric IS NOT NULL")
        preds.append(f"{alias}.value_numeric {safe_op} ?")
        params.append(spec.lab_threshold)
    if med_date_col is not None:
        if spec.temporal_relation == "after":
            preds.append(f"{alias}.observation_date > {med_date_col}")
        elif spec.temporal_relation == "before":
            preds.append(f"{alias}.observation_date < {med_date_col}")
    return preds, params


def build_cohort_count_sql(spec: CohortQuerySpec) -> tuple[str, tuple[Any, ...]]:
    """Compile a validated `CohortQuerySpec` into a parameterized distinct-patient COUNT SQL."""
    cte_sql, params, final_cte = _build_base_eligible_cte(spec)
    sql = f"{cte_sql}\nSELECT COUNT(DISTINCT patient_key) AS eligible_patient_count\nFROM {final_cte};"
    return sql, tuple(params)


def build_eligible_patients_sql(spec: CohortQuerySpec) -> tuple[str, tuple[Any, ...]]:
    """Internal helper returning DISTINCT eligible `patient_key` values (never expose publicly)."""
    cte_sql, params, final_cte = _build_base_eligible_cte(spec)
    sql = f"{cte_sql}\nSELECT DISTINCT patient_key\nFROM {final_cte};"
    return sql, tuple(params)


def build_cohort_explanation(spec: CohortQuerySpec) -> dict[str, Any]:
    """Produce a safe textual explanation of all criteria applied by the query."""
    parts: list[str] = []
    if spec.diagnosis_code:
        parts.append(f"diagnosis code '{spec.diagnosis_code}' on any date")
    if spec.medication_ingredient == "metformin" and not spec.medication_code:
        parts.append("normalized metformin exposure (is_metformin = 1, including validated combination products)")
    elif spec.medication_code and spec.medication_ingredient:
        parts.append(
            f"medication code '{spec.medication_code}' and generic ingredient '{spec.medication_ingredient}'"
        )
    elif spec.medication_code:
        parts.append(f"medication code '{spec.medication_code}'")
    elif spec.medication_ingredient:
        parts.append(f"normalized generic ingredient '{spec.medication_ingredient}'")

    if spec.min_age_at_med_start is not None and spec.max_age_at_med_start is not None:
        parts.append(
            f"exact calendar age between {spec.min_age_at_med_start} and {spec.max_age_at_med_start} (inclusive) on earliest medication START date"
        )
    elif spec.min_age_at_med_start is not None:
        parts.append(
            f"exact calendar age >= {spec.min_age_at_med_start} on earliest medication START date (March 1 leap-day policy)"
        )
    elif spec.max_age_at_med_start is not None:
        parts.append(
            f"exact calendar age <= {spec.max_age_at_med_start} on earliest medication START date (March 1 leap-day policy)"
        )

    if spec.lab_code:
        lab_desc = f"numeric observation code '{spec.lab_code}'"
        if spec.lab_unit:
            lab_desc += f" in standardized unit '{spec.lab_unit}'"
        if spec.lab_operator and spec.lab_threshold is not None:
            lab_desc += f" with value {spec.lab_operator} {spec.lab_threshold}"
        if spec.temporal_relation == "after":
            lab_desc += " on a calendar date strictly after earliest medication START date"
        elif spec.temporal_relation == "before":
            lab_desc += " on a calendar date strictly before earliest medication START date"
        elif spec.has_medication_filter:
            lab_desc += " on any calendar date"
        parts.append(lab_desc)

    return {
        "summary": "Distinct patients matching: " + "; ".join(parts) + ".",
        "diagnosis_code": spec.diagnosis_code,
        "medication_code": spec.medication_code,
        "medication_ingredient": spec.medication_ingredient,
        "min_age_at_med_start": spec.min_age_at_med_start,
        "max_age_at_med_start": spec.max_age_at_med_start,
        "lab_code": spec.lab_code,
        "lab_unit": spec.lab_unit,
        "lab_operator": spec.lab_operator,
        "lab_threshold": spec.lab_threshold,
        "temporal_relation": spec.temporal_relation,
        "counting_method": "distinct_patients_via_exists",
        "age_calculation_policy": (
            "Exact calendar-aware age using year difference minus 1 when event MM-DD < birth MM-DD "
            "(leap-day birthdays born Feb 29 advance age on March 1 in non-leap years)."
            if spec.has_age_filter
            else None
        ),
        "privacy_policy": (
            f"Counts below {MIN_COHORT_SIZE} are suppressed with an identical generic response. "
            "Intermediate cohort funnel counts are intentionally omitted to prevent subtraction/differencing leaks."
        ),
    }
