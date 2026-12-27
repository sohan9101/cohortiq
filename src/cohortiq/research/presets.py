"""Reusable research presets executed through the generic CohortIQ query engine."""

from __future__ import annotations

from cohortiq.research.models import CohortQuerySpec

PRESETS: dict[str, CohortQuerySpec] = {
    "mandatory": CohortQuerySpec(
        name="mandatory",
        description=(
            "Patients aged >= 18 on their earliest metformin START date, with type 2 diabetes "
            "(SNOMED 44054006, any date), and at least one HbA1c (LOINC 4548-4, %) strictly > 5.7 "
            "on a calendar date strictly after their first metformin date."
        ),
        diagnosis_code="44054006",
        medication_ingredient="metformin",
        min_age_at_med_start=18,
        lab_code="4548-4",
        lab_unit="%",
        lab_operator=">",
        lab_threshold=5.7,
        temporal_relation="after",
    ),
    "type2_diabetes": CohortQuerySpec(
        name="type2_diabetes",
        description="Distinct patients with a type 2 diabetes diagnosis (SNOMED 44054006) on any date.",
        diagnosis_code="44054006",
    ),
    "metformin_patients": CohortQuerySpec(
        name="metformin_patients",
        description="Distinct patients with at least one normalized metformin prescription (including validated combination products).",
        medication_ingredient="metformin",
    ),
    "hba1c_gt_6_5": CohortQuerySpec(
        name="hba1c_gt_6_5",
        description="Distinct patients with at least one HbA1c (LOINC 4548-4, %) strictly > 6.5% on any date.",
        lab_code="4548-4",
        lab_unit="%",
        lab_operator=">",
        lab_threshold=6.5,
    ),
    "adult_metformin_hba1c_before": CohortQuerySpec(
        name="adult_metformin_hba1c_before",
        description=(
            "Distinct patients aged >= 18 on their earliest metformin START date who had at least one "
            "HbA1c (LOINC 4548-4, %) strictly > 5.7% on a calendar date strictly before their first metformin date. "
            "(Does not filter by diabetes diagnosis code.)"
        ),
        medication_ingredient="metformin",
        min_age_at_med_start=18,
        lab_code="4548-4",
        lab_unit="%",
        lab_operator=">",
        lab_threshold=5.7,
        temporal_relation="before",
    ),
}


def get_preset(name: str) -> CohortQuerySpec:
    """Lookup a preset by name (case-insensitive)."""
    key = name.strip().lower()
    if key not in PRESETS:
        available = ", ".join(sorted(PRESETS))
        raise KeyError(f"Unknown preset '{name}'. Available presets: {available}")
    return PRESETS[key]


def list_presets() -> list[dict[str, str]]:
    """Return safe metadata listing available research presets."""
    return [
        {"name": spec.name, "description": spec.description}
        for spec in PRESETS.values()
    ]
