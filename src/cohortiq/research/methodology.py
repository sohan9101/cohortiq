"""Deterministic Research Methodology Advisor for CohortIQ Phase 5.3.

IMPORTANT:
- Strictly deterministic, auditable, rule-based templates using Python 3.11 stdlib.
- Does NOT use generative AI, LLMs, external APIs, or network requests.
- Does NOT open the SQLite warehouse, read raw CSV files, inspect patient records,
  execute cohort queries, or depend on the underlying cohort size.
- Does NOT echo unrecognized custom codes, ingredients, units, or free-text fields.
- Provides research methodology guidance only — NOT clinical diagnosis, treatment
  advice, or automated scientific validation.
"""

from __future__ import annotations

from typing import Any

from cohortiq.research.models import (
    ALLOWED_QUERY_KEYS,
    CohortQuerySpec,
    QueryValidationError,
)
from cohortiq.research.privacy_guard import MIN_COHORT_SIZE
from cohortiq.research.query_builder import (
    APPROVED_DIAGNOSIS_LABELS,
    APPROVED_INGREDIENT_LABELS,
    APPROVED_LAB_LABELS,
    APPROVED_MEDICATION_CODE_LABELS,
    APPROVED_UNIT_LABELS,
    build_cohort_explanation,
)

ADVISOR_MODE = "deterministic_rule_based"
ADVISOR_DISCLAIMER = (
    "Deterministic research methodology guidance — not clinical advice or scientific validation."
)

# Reject free-text metadata keys ('name', 'description') in addition to all
# unknown/forbidden keys so arbitrary strings cannot enter methodology requests.
METHODOLOGY_ALLOWED_KEYS: frozenset[str] = ALLOWED_QUERY_KEYS - {"name", "description"}


def _safe_diagnosis_label(code: str) -> str:
    return APPROVED_DIAGNOSIS_LABELS.get(code, "specified diagnosis code")


def _safe_med_code_label(code: str) -> str:
    return APPROVED_MEDICATION_CODE_LABELS.get(code, "specified medication code")


def _safe_ingredient_label(ingredient: str) -> str:
    return APPROVED_INGREDIENT_LABELS.get(ingredient, "specified generic ingredient")


def _safe_lab_label(code: str) -> str:
    return APPROVED_LAB_LABELS.get(code, "specified observation code")


def _safe_unit_label(unit: str) -> str:
    return f"'{unit}'" if unit in APPROVED_UNIT_LABELS else "specified standardized unit"


def _build_population_definition(spec: CohortQuerySpec) -> str:
    clauses: list[str] = []
    if spec.diagnosis_code is not None:
        clauses.append(f"with recorded diagnosis {_safe_diagnosis_label(spec.diagnosis_code)} on any date")
    if spec.medication_code is not None and spec.medication_ingredient is not None:
        clauses.append(
            f"with medication {_safe_med_code_label(spec.medication_code)} matching {_safe_ingredient_label(spec.medication_ingredient)}"
        )
    elif spec.medication_ingredient is not None:
        clauses.append(f"with {_safe_ingredient_label(spec.medication_ingredient)}")
    elif spec.medication_code is not None:
        clauses.append(f"with recorded medication {_safe_med_code_label(spec.medication_code)}")

    if spec.min_age_at_med_start is not None and spec.max_age_at_med_start is not None:
        clauses.append(
            f"aged {spec.min_age_at_med_start} to {spec.max_age_at_med_start} years (inclusive) on their earliest valid matching medication START calendar date"
        )
    elif spec.min_age_at_med_start is not None:
        clauses.append(
            f"aged {spec.min_age_at_med_start} years or older on their earliest valid matching medication START calendar date"
        )
    elif spec.max_age_at_med_start is not None:
        clauses.append(
            f"aged {spec.max_age_at_med_start} years or younger on their earliest valid matching medication START calendar date"
        )

    if spec.lab_code is not None:
        lab_txt = f"with at least one numeric {_safe_lab_label(spec.lab_code)} observation"
        if spec.lab_unit is not None:
            lab_txt += f" in standardized unit {_safe_unit_label(spec.lab_unit)}"
        if spec.lab_operator is not None and spec.lab_threshold is not None:
            lab_txt += f" meeting value {spec.lab_operator} {spec.lab_threshold}"
        if spec.has_medication_filter and spec.temporal_relation == "after":
            lab_txt += " on a calendar date strictly after the earliest medication START date"
        elif spec.has_medication_filter and spec.temporal_relation == "before":
            lab_txt += " on a calendar date strictly before the earliest medication START date"
        clauses.append(lab_txt)

    return "Distinct patients in the normalized local warehouse " + "; ".join(clauses) + "."


def generate_methodology_guidance(spec: CohortQuerySpec) -> dict[str, Any]:
    """Generate deterministic, criteria-only research methodology guidance."""
    if not isinstance(spec, CohortQuerySpec):
        raise QueryValidationError("A validated CohortQuerySpec instance is required.")

    explanation = build_cohort_explanation(spec)
    applied_rules: list[str] = []
    clinical_criteria: list[dict[str, str]] = []
    interpretation_guidance: list[dict[str, str]] = []
    limitations: list[dict[str, str]] = []
    future_research: list[dict[str, Any]] = []

    def _track(rule_id: str) -> str:
        applied_rules.append(rule_id)
        return rule_id

    # 1. Research design classification
    if spec.has_medication_filter and spec.lab_code is not None and spec.temporal_relation in ("after", "before"):
        design = {
            "rule_id": _track("DESIGN_TEMP_ANCHORED_COHORT"),
            "classification": "Retrospective observational temporally anchored cohort count",
            "description": (
                "Identifies distinct patients meeting specified inclusion criteria with a strict "
                "calendar-date ordering between a numeric observation and the patient's earliest "
                "valid medication START date. Does not include a comparator arm or outcome model."
            ),
        }
    else:
        design = {
            "rule_id": _track("DESIGN_DESCRIPTIVE_COHORT"),
            "classification": "Retrospective observational descriptive cohort count",
            "description": (
                "Enumerates distinct patients satisfying one or more coded clinical inclusion "
                "criteria in the normalized warehouse without temporal exposure-outcome modeling "
                "or a control group."
            ),
        }

    # 2. Diagnosis rules
    if spec.diagnosis_code is not None:
        safe_diag = _safe_diagnosis_label(spec.diagnosis_code)
        clinical_criteria.append(
            {
                "rule_id": _track("DIAG_INCLUSION"),
                "domain": "Diagnosis",
                "title": f"Recorded diagnosis: {safe_diag}",
                "detail": (
                    f"Includes patients with at least one accepted condition record coded as {safe_diag} "
                    "on any calendar date in the warehouse."
                ),
            }
        )
        limitations.append(
            {
                "rule_id": _track("DIAG_VS_CONFIRMED_DISEASE"),
                "title": "Recorded diagnosis differs from confirmed disease",
                "detail": (
                    "A recorded diagnosis code indicates coded documentation in the source file, "
                    "not independently adjudicated clinical confirmation or current disease severity."
                ),
            }
        )
        if spec.has_medication_filter or spec.lab_code is not None:
            limitations.append(
                {
                    "rule_id": _track("DIAG_TIMING_UNCONSTRAINED"),
                    "title": "Diagnosis timing is unconstrained",
                    "detail": (
                        "The diagnosis record may occur before, on, or after any medication start "
                        "or observation date unless constrained separately outside this engine."
                    ),
                }
            )
        interpretation_guidance.append(
            {
                "rule_id": _track("INTERP_DIAG_SUPPORTED"),
                "scope": "supported",
                "statement": f"Counts distinct patients with a recorded {safe_diag} diagnosis entry.",
            }
        )

    # 3. Medication rules
    if spec.has_medication_filter:
        if spec.medication_ingredient == "metformin":
            med_detail = (
                "Matches normalized metformin prescriptions using is_metformin = 1, which maps "
                "RxNorm 860975 and validated metformin-containing combination products via "
                "controlled case-insensitive ingredient matching."
            )
        elif spec.medication_ingredient is not None:
            med_detail = (
                f"Matches normalized prescriptions whose generic name equals {_safe_ingredient_label(spec.medication_ingredient)}."
            )
        else:
            med_detail = f"Matches prescriptions recorded under {_safe_med_code_label(spec.medication_code or '')}."

        if spec.has_age_filter or spec.temporal_relation in ("after", "before"):
            med_detail += (
                " Earliest valid START calendar date is computed across all matching medication "
                "records before applying age filtering or temporal comparisons."
            )

        clinical_criteria.append(
            {
                "rule_id": _track("MED_EXPOSURE_DEFINITION"),
                "domain": "Medication",
                "title": "Normalized medication exposure",
                "detail": med_detail,
            }
        )
        limitations.append(
            {
                "rule_id": _track("MED_NOT_ADHERENCE"),
                "title": "Prescription records do not prove consumption or adherence",
                "detail": (
                    "Medication records reflect documented prescriptions or orders only; they do "
                    "not confirm patient adherence, actual dispensing, dose adequacy, or treatment duration."
                ),
            }
        )
        if spec.has_age_filter or spec.temporal_relation in ("after", "before"):
            interpretation_guidance.append(
                {
                    "rule_id": _track("INTERP_MED_ANCHOR_SUPPORTED"),
                    "scope": "supported",
                    "statement": (
                        "Anchors patient age and/or observation ordering to each patient's earliest "
                        "valid matching medication START calendar date."
                    ),
                }
            )
        interpretation_guidance.append(
            {
                "rule_id": _track("INTERP_MED_NOT_EFFECT"),
                "scope": "not_supported",
                "statement": "Cannot establish medication adherence, dosage effectiveness, or pharmacological response.",
            }
        )

    # 4. Age rules
    if spec.has_age_filter:
        if spec.min_age_at_med_start is not None and spec.max_age_at_med_start is not None:
            age_title = f"Age {spec.min_age_at_med_start}–{spec.max_age_at_med_start} at medication initiation"
        elif spec.min_age_at_med_start is not None:
            age_title = f"Age >= {spec.min_age_at_med_start} at medication initiation"
        else:
            age_title = f"Age <= {spec.max_age_at_med_start} at medication initiation"

        clinical_criteria.append(
            {
                "rule_id": _track("AGE_AT_MED_START"),
                "domain": "Age",
                "title": age_title,
                "detail": (
                    "Evaluates exact calendar-aware age on the patient's earliest valid matching "
                    "medication START calendar date (never current age, age at diagnosis, or "
                    "approximate /365 division). Leap-day birthdays (Feb 29) advance age on "
                    "March 1 in non-leap years."
                ),
            }
        )
        limitations.append(
            {
                "rule_id": _track("AGE_NOT_CURRENT"),
                "title": "Age reflects initiation date, not current age",
                "detail": (
                    "Patients included under an age-at-initiation filter may belong to different "
                    "age brackets today or at the time of subsequent laboratory measurements."
                ),
            }
        )

    # 5. Laboratory rules
    if spec.lab_code is not None:
        safe_lab = _safe_lab_label(spec.lab_code)
        lab_detail = f"Requires at least one numeric observation coded as {safe_lab}"
        if spec.lab_unit is not None:
            lab_detail += f" with standardized unit {_safe_unit_label(spec.lab_unit)}"
        if spec.lab_operator is not None and spec.lab_threshold is not None:
            lab_detail += f" satisfying {spec.lab_operator} {spec.lab_threshold}"
        lab_detail += ". Non-numeric or quarantined-unit records are excluded."

        clinical_criteria.append(
            {
                "rule_id": _track("LAB_CRITERION_DEFINITION"),
                "domain": "Laboratory / Observation",
                "title": f"Numeric observation: {safe_lab}",
                "detail": lab_detail,
            }
        )
        limitations.append(
            {
                "rule_id": _track("LAB_NOT_LATEST_VALUE"),
                "title": "Qualifying observation may not be the latest measurement",
                "detail": (
                    "Cohort inclusion triggers when at least one qualifying measurement exists; "
                    "it does not summarize the patient's most recent, average, or sustained value."
                ),
            }
        )
        limitations.append(
            {
                "rule_id": _track("LAB_NOT_DIAGNOSIS"),
                "title": "Single laboratory threshold is not a standalone diagnosis",
                "detail": (
                    "Meeting a numeric laboratory threshold once does not independently establish "
                    "a clinical diagnosis or confirm chronic glycemic or organ status."
                ),
            }
        )
        limitations.append(
            {
                "rule_id": _track("LAB_NO_BASELINE_CHANGE"),
                "title": "No baseline comparison or trend assessment",
                "detail": (
                    "This query does not compare against a prior baseline measurement, so it "
                    "cannot determine whether the laboratory value improved, worsened, or stayed stable."
                ),
            }
        )
        interpretation_guidance.append(
            {
                "rule_id": _track("INTERP_LAB_SUPPORTED"),
                "scope": "supported",
                "statement": f"Confirms existence of at least one qualifying numeric {safe_lab} measurement matching the specified criteria.",
            }
        )
        interpretation_guidance.append(
            {
                "rule_id": _track("INTERP_LAB_NOT_TREND"),
                "scope": "not_supported",
                "statement": "Cannot establish clinical improvement, deterioration, sustained elevation, or diagnostic confirmation from a single threshold.",
            }
        )

    # 6. Temporal definition
    if spec.has_medication_filter and spec.lab_code is not None:
        if spec.temporal_relation == "after":
            temporal_definition = {
                "rule_id": _track("TEMP_STRICT_AFTER"),
                "relation": "after",
                "title": "Strictly after earliest medication START date",
                "detail": (
                    "Qualifying observations must occur on a strictly later literal calendar date "
                    "than the patient's earliest valid medication START date (observation_date > "
                    "first_med_date). Same-day observations are explicitly excluded."
                ),
            }
            limitations.append(
                {
                    "rule_id": _track("TEMP_NO_FIXED_WINDOW"),
                    "title": "No fixed follow-up duration",
                    "detail": (
                        "A strictly later calendar day may be one day or several years after "
                        "medication initiation; no uniform follow-up window is enforced."
                    ),
                }
            )
            interpretation_guidance.append(
                {
                    "rule_id": _track("INTERP_TEMP_NO_CAUSATION"),
                    "scope": "not_supported",
                    "statement": (
                        "Temporal ordering (observation after medication start) does NOT establish "
                        "that the medication caused the observed laboratory value."
                    ),
                }
            )
        elif spec.temporal_relation == "before":
            temporal_definition = {
                "rule_id": _track("TEMP_STRICT_BEFORE"),
                "relation": "before",
                "title": "Strictly before earliest medication START date",
                "detail": (
                    "Qualifying observations must occur on a strictly earlier literal calendar date "
                    "than the patient's earliest valid medication START date (observation_date < "
                    "first_med_date). Same-day observations are explicitly excluded."
                ),
            }
            limitations.append(
                {
                    "rule_id": _track("TEMP_NO_FIXED_WINDOW_BEFORE"),
                    "title": "No fixed lookback window",
                    "detail": (
                        "A strictly earlier calendar day may precede medication initiation by any "
                        "duration; no bounded baseline lookback window is enforced."
                    ),
                }
            )
            interpretation_guidance.append(
                {
                    "rule_id": _track("INTERP_TEMP_PRE_CONTEXT"),
                    "scope": "not_supported",
                    "statement": (
                        "Pre-initiation observations reflect prior measurements only and cannot "
                        "evaluate post-treatment response or medication effectiveness."
                    ),
                }
            )
        else:
            temporal_definition = {
                "rule_id": _track("TEMP_UNCONSTRAINED_DATE"),
                "relation": "any",
                "title": "Any calendar date relative to medication start",
                "detail": (
                    "No strict before/after calendar ordering is enforced between the medication "
                    "START date and the observation date; qualifying events may occur in any order."
                ),
            }
            interpretation_guidance.append(
                {
                    "rule_id": _track("INTERP_TEMP_NO_ORDER"),
                    "scope": "not_supported",
                    "statement": "Cannot infer whether the observation occurred before, on, or after medication initiation.",
                }
            )
    else:
        temporal_definition = {
            "rule_id": _track("TEMP_NOT_APPLICABLE"),
            "relation": None,
            "title": "No medication-relative temporal constraint",
            "detail": (
                "Because the query does not combine a medication criterion with an observation "
                "criterion, no cross-event calendar ordering is applied."
            ),
        }

    # 7. Counting methodology
    counting = {
        "rule_id": _track("COUNT_DISTINCT_PATIENTS"),
        "title": "Distinct eligible patient counting",
        "detail": (
            "Evaluates COUNT(DISTINCT patient_key) using EXISTS subqueries for matching "
            "observations so patients with multiple prescriptions, diagnoses, or laboratory "
            "readings are counted at most once."
        ),
    }
    interpretation_guidance.append(
        {
            "rule_id": _track("INTERP_DISTINCT_COUNT"),
            "scope": "supported",
            "statement": "Prevents double counting of repeated prescriptions, diagnoses, or duplicate/multiple lab observations.",
        }
    )

    # 8. General methodological limitations (always applicable to observational warehouse counts)
    limitations.extend(
        [
            {
                "rule_id": _track("LIM_OBSERVATIONAL_DESIGN"),
                "title": "Observational cohort selection",
                "detail": (
                    "Eligibility depends on recorded synthetic healthcare events rather than "
                    "randomized assignment or prospective protocol-driven measurement."
                ),
            },
            {
                "rule_id": _track("LIM_CONFOUNDING_SELECTION_BIAS"),
                "title": "Potential confounding and selection bias",
                "detail": (
                    "Unmeasured factors (such as comorbidities, disease severity, care access, or "
                    "testing frequency) can influence which patients receive prescriptions and labs."
                ),
            },
            {
                "rule_id": _track("LIM_INCOMPLETE_RECORDS"),
                "title": "Potential missing or incomplete records",
                "detail": (
                    "Absent diagnoses, unmapped codes, or quarantined incompatible units mean "
                    "eligible patients without compliant records may not be captured."
                ),
            },
            {
                "rule_id": _track("LIM_NO_CAUSAL_INFERENCE"),
                "title": "No causal inference from cohort counts alone",
                "detail": (
                    "Descriptive distinct-patient counts cannot establish causality, treatment "
                    "efficacy, safety risks, or clinical guidelines."
                ),
            },
            {
                "rule_id": _track("LIM_SYNTHETIC_GENERALIZABILITY"),
                "title": "Limited generalizability beyond supplied synthetic dataset",
                "detail": (
                    "Results apply only to the synthetic dataset loaded in the local warehouse "
                    "and should not be extrapolated to real-world patient populations."
                ),
            },
        ]
    )

    # 9. Suggested future research (non-executing, explicitly tagged)
    if spec.lab_code is not None:
        future_research.append(
            {
                "rule_id": _track("FUTURE_BASELINE_FOLLOWUP"),
                "title": "Baseline versus follow-up laboratory comparison",
                "detail": (
                    "Compare a defined pre-index baseline measurement against a matched follow-up "
                    "measurement within the same patient cohort to evaluate directional change."
                ),
                "executable": False,
                "status_label": "Future research — not currently executable",
            }
        )
    if spec.has_medication_filter and spec.lab_code is not None and spec.temporal_relation in ("after", "before"):
        future_research.append(
            {
                "rule_id": _track("FUTURE_FOLLOWUP_WINDOW"),
                "title": "Defined follow-up or lookback windows",
                "detail": (
                    "Constrain qualifying observations to clinically meaningful intervals "
                    "(such as 90–180 days post-initiation) to improve measurement comparability."
                ),
                "executable": False,
                "status_label": "Future research — not currently executable",
            }
        )
    if spec.has_medication_filter:
        future_research.append(
            {
                "rule_id": _track("FUTURE_COMPARATOR_COHORT"),
                "title": "Appropriate comparator cohort design",
                "detail": (
                    "Define an active-comparator or matched reference cohort to evaluate "
                    "outcomes relative to an alternative treatment strategy."
                ),
                "executable": False,
                "status_label": "Future research — not currently executable",
            }
        )
        future_research.append(
            {
                "rule_id": _track("FUTURE_ADHERENCE_ANALYSIS"),
                "title": "Medication adherence analysis (with dispensing data)",
                "detail": (
                    "Incorporate pharmacy fill intervals or proportion-of-days-covered metrics "
                    "if suitable dispensing data becomes available."
                ),
                "executable": False,
                "status_label": "Future research — not currently executable",
            }
        )
    future_research.append(
        {
            "rule_id": _track("FUTURE_CONFOUNDING_ADJUSTMENT"),
            "title": "Confounding adjustment and multivariable modeling",
            "detail": (
                "Apply stratification, multivariable regression, or propensity-score methods "
                "using approved covariates in an appropriately governed research environment."
            ),
            "executable": False,
            "status_label": "Future research — not currently executable",
        }
    )

    # 10. Privacy considerations
    privacy_considerations = [
        {
            "rule_id": _track("PRIV_MINIMUM_COHORT_THRESHOLD"),
            "title": f"Minimum cohort disclosure threshold (k >= {MIN_COHORT_SIZE})",
            "detail": (
                f"When executed, cohort counts below {MIN_COHORT_SIZE} return an identical generic "
                "suppressed payload whose body omits execution timing metadata. This methodology "
                "output never inspects, reveals, or depends on the underlying cohort size."
            ),
        },
        {
            "rule_id": _track("PRIV_CRITERIA_ONLY_NO_DB"),
            "title": "Zero database or patient-record access",
            "detail": (
                "Methodology guidance is derived strictly from validated query criteria using "
                "fixed templates — no warehouse queries, raw CSV reads, counts, identifiers, or "
                "pseudonyms are accessed."
            ),
        },
        {
            "rule_id": _track("PRIV_RESIDUAL_DIFFERENCING_RISK"),
            "title": "Residual repeated-query risk",
            "detail": (
                "Threshold suppression alone does not eliminate repeated-query differencing "
                "attacks or HTTP timing side channels. Use caution when issuing overlapping queries."
            ),
        },
    ]

    return {
        "status": "ok",
        "advisor_mode": ADVISOR_MODE,
        "disclaimer": ADVISOR_DISCLAIMER,
        "research_question_summary": explanation["summary"],
        "research_design": design,
        "population_definition": _build_population_definition(spec),
        "clinical_criteria": clinical_criteria,
        "temporal_definition": temporal_definition,
        "counting_methodology": counting,
        "interpretation_guidance": interpretation_guidance,
        "methodological_limitations": limitations,
        "suggested_future_research": future_research,
        "privacy_considerations": privacy_considerations,
        "applied_rule_ids": sorted(set(applied_rules)),
    }


def generate_methodology_from_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Strictly validate an untrusted query object (no free-text metadata) and return guidance."""
    if not isinstance(raw, dict):
        raise QueryValidationError("Methodology request must be a JSON object.")

    extra_free_text = sorted(k for k in raw.keys() if k in ("name", "description"))
    if extra_free_text:
        raise QueryValidationError("Free-text metadata fields are not permitted for methodology requests.")

    unknown = sorted(k for k in raw.keys() if k not in METHODOLOGY_ALLOWED_KEYS)
    if unknown:
        # Delegate to CohortQuerySpec.from_dict only after checking forbidden/unknown keys uniformly.
        CohortQuerySpec.from_dict(raw)
        raise QueryValidationError("Unsupported fields supplied to methodology endpoint.")

    spec = CohortQuerySpec.from_dict(raw)
    return generate_methodology_guidance(spec)
