"""Deterministic synthetic CSV fixture generators for CohortIQ Resilience Lab.

All generated identifiers, dates, codes, and free-text markers are completely
artificial. The real clinical dataset is never read or copied.
"""

from __future__ import annotations

import csv
from pathlib import Path

PATIENT_HEADERS = ["Id", "BIRTHDATE", "DEATHDATE", "GENDER", "RACE", "ETHNICITY", "MARITAL"]
CONDITION_HEADERS = ["START", "STOP", "PATIENT", "CODE", "DESCRIPTION"]
MEDICATION_HEADERS = ["START", "STOP", "PATIENT", "CODE", "DESCRIPTION", "DISPENSES", "REASONCODE", "REASONDESCRIPTION"]
OBSERVATION_HEADERS = ["DATE", "PATIENT", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"]

# Harmless artificial free-text marker used only in Scenario H redaction testing.
SYNTHETIC_REDACTION_MARKER = "SYNTHETIC_FREE_TEXT_MARKER_DO_NOT_STORE"


def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        writer.writerows(rows)


def _write_base_control(
    target_dir: Path,
    *,
    conditions: list[list[str]] | None = None,
    medications: list[list[str]] | None = None,
    observations: list[list[str]] | None = None,
) -> None:
    """Write a minimal valid control synthetic dataset using standard schemas."""
    _write_csv(
        target_dir / "patients.csv",
        PATIENT_HEADERS,
        [
            ["SYN-CTRL-01", "1982-04-12", "", "F", "white", "nonhispanic", "M"],
            ["SYN-CTRL-02", "1975-09-30", "", "M", "asian", "nonhispanic", "S"],
        ],
    )
    _write_csv(
        target_dir / "conditions.csv",
        CONDITION_HEADERS,
        conditions
        if conditions is not None
        else [["2020-01-15", "", "SYN-CTRL-01", "44054006", "Diabetes"]],
    )
    _write_csv(
        target_dir / "medications.csv",
        MEDICATION_HEADERS,
        medications
        if medications is not None
        else [
            [
                "2020-02-01T09:00:00Z",
                "",
                "SYN-CTRL-01",
                "860975",
                "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
                "1",
                "44054006",
                "Diabetes",
            ]
        ],
    )
    _write_csv(
        target_dir / "observations.csv",
        OBSERVATION_HEADERS,
        observations
        if observations is not None
        else [
            [
                "2020-03-01T10:00:00Z",
                "SYN-CTRL-01",
                "4548-4",
                "Hemoglobin A1c/Hemoglobin.total in Blood",
                "6.2",
                "%",
                "numeric",
            ]
        ],
    )


def build_scenario_fixture(scenario_id: str, target_dir: Path) -> None:
    """Generate an isolated deterministic 4-CSV fixture for one resilience scenario."""
    if scenario_id == "invalid_calendar_date":
        _write_base_control(
            target_dir,
            conditions=[
                ["2020-01-15", "", "SYN-CTRL-01", "44054006", "Diabetes"],
                ["2021-02-29", "", "SYN-CTRL-02", "15777000", "Prediabetes"],
            ],
        )
        return

    if scenario_id == "unknown_patient_reference":
        _write_base_control(
            target_dir,
            conditions=[
                ["2020-01-15", "", "SYN-CTRL-01", "44054006", "Diabetes"],
                ["2020-05-10", "", "SYN-ORPHAN-999", "44054006", "Diabetes"],
            ],
        )
        return

    if scenario_id == "exact_duplicate_observation":
        dup_row = [
            "2020-03-01T10:00:00Z",
            "SYN-CTRL-01",
            "4548-4",
            "Hemoglobin A1c/Hemoglobin.total in Blood",
            "6.2",
            "%",
            "numeric",
        ]
        control_row = [
            "2020-04-01T10:00:00Z",
            "SYN-CTRL-02",
            "4548-4",
            "Hemoglobin A1c/Hemoglobin.total in Blood",
            "5.4",
            "%",
            "numeric",
        ]
        _write_base_control(target_dir, observations=[dup_row, list(dup_row), control_row])
        return

    if scenario_id == "incompatible_lab_unit":
        _write_base_control(
            target_dir,
            observations=[
                [
                    "2020-03-01T10:00:00Z",
                    "SYN-CTRL-01",
                    "33914-3",
                    "Glomerular filtration rate/1.73 sq M.predicted",
                    "82",
                    "mL/min/{1.73_m2}",
                    "numeric",
                ],
                [
                    "2020-03-02T10:00:00Z",
                    "SYN-CTRL-02",
                    "33914-3",
                    "Estimated Glomerular Filtration Rate",
                    "75",
                    "mL/min",
                    "numeric",
                ],
            ],
        )
        return

    if scenario_id == "invalid_medication_interval":
        _write_base_control(
            target_dir,
            medications=[
                [
                    "2020-02-01T09:00:00Z",
                    "2020-03-01T09:00:00Z",
                    "SYN-CTRL-01",
                    "860975",
                    "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
                    "1",
                    "44054006",
                    "Diabetes",
                ],
                [
                    "2020-06-15T14:00:00Z",
                    "2020-06-10T10:00:00Z",
                    "SYN-CTRL-02",
                    "860975",
                    "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
                    "1",
                    "44054006",
                    "Diabetes",
                ],
            ],
        )
        return

    if scenario_id == "literal_null_unit":
        _write_base_control(
            target_dir,
            observations=[
                [
                    "2020-03-01T10:00:00Z",
                    "SYN-CTRL-01",
                    "4548-4",
                    "Hemoglobin A1c/Hemoglobin.total in Blood",
                    "6.2",
                    "%",
                    "numeric",
                ],
                [
                    "2020-03-05T10:00:00Z",
                    "SYN-CTRL-02",
                    "69453-9",
                    "Cause of Death [US Standard Certificate of Death]",
                    "Synthetic certificate entry",
                    "null",
                    "text",
                ],
            ],
        )
        return

    if scenario_id == "unknown_medication_code":
        _write_base_control(
            target_dir,
            medications=[
                [
                    "2020-02-01T09:00:00Z",
                    "",
                    "SYN-CTRL-01",
                    "860975",
                    "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
                    "1",
                    "44054006",
                    "Diabetes",
                ],
                [
                    "2020-04-01T09:00:00Z",
                    "",
                    "SYN-CTRL-02",
                    "999888777",
                    "SyntheticCompound Alpha 10 MG Capsule",
                    "1",
                    "",
                    "",
                ],
            ],
        )
        return

    if scenario_id == "non_allowlisted_free_text":
        _write_base_control(
            target_dir,
            observations=[
                [
                    "2020-03-01T10:00:00Z",
                    "SYN-CTRL-01",
                    "72166-2",
                    "Tobacco smoking status NHIS",
                    "Never smoker",
                    "",
                    "text",
                ],
                [
                    "2020-03-02T10:00:00Z",
                    "SYN-CTRL-02",
                    "69453-9",
                    "Cause of Death [US Standard Certificate of Death]",
                    SYNTHETIC_REDACTION_MARKER,
                    "null",
                    "text",
                ],
            ],
        )
        return

    raise ValueError(f"Unknown resilience scenario: {scenario_id}")


def build_alternative_dataset_fixture(target_dir: Path) -> None:
    """Create a completely separate 15-patient synthetic dataset for reusability validation.

    Independently expected outcomes (not computed from the query engine):
      - Mandatory query (adult T2D + metformin + HbA1c > 5.7% strictly after):
        ALT-PT-00 and ALT-PT-04 through ALT-PT-12 => exactly 10 patients (released).
      - Excluded from mandatory:
        * ALT-PT-01: first metformin at age 17 (later dose at 19 does not override earliest)
        * ALT-PT-02: HbA1c == 5.7% exactly
        * ALT-PT-03: HbA1c on same calendar day as first metformin
        * ALT-PT-13: no T2D diagnosis
        * ALT-PT-14: no metformin prescription
      - Prediabetes code 15777000: 9 patients (suppressed).
      - Rare code 9990001: 1 patient (suppressed).
      - Absent code 9990000: 0 patients (suppressed).
      - Contains 1 invalid condition date, 1 incompatible eGFR unit, 1 unmapped medication code.
    """
    patients: list[list[str]] = [
        ["ALT-PT-00", "2002-03-10", "", "F", "white", "nonhispanic", "S"],  # Exact 18 on 2020-03-10
        ["ALT-PT-01", "2002-03-11", "", "M", "asian", "nonhispanic", "S"],  # 17 on 2020-03-10 (early med!)
        ["ALT-PT-02", "1980-01-01", "", "F", "black", "nonhispanic", "M"],  # HbA1c == 5.7
        ["ALT-PT-03", "1981-01-01", "", "M", "white", "hispanic", "M"],     # Same-day HbA1c
        ["ALT-PT-04", "1979-05-05", "", "F", "white", "nonhispanic", "M"],  # Multiple qualifying HbA1c
    ]
    for i in range(5, 15):
        patients.append([f"ALT-PT-{i:02d}", "1975-06-15", "", "M" if i % 2 else "F", "white", "nonhispanic", "M"])

    conditions: list[list[str]] = []
    for i in range(15):
        pid = f"ALT-PT-{i:02d}"
        if i != 13:
            conditions.append(["2019-01-01", "", pid, "44054006", "Diabetes"])
        if i < 9:
            conditions.append(["2019-06-01", "", pid, "15777000", "Prediabetes"])
    conditions.append(["2019-07-01", "", "ALT-PT-00", "9990001", "Synthetic rare condition"])
    # One invalid calendar date (must be rejected & audited)
    conditions.append(["2021-02-29", "", "ALT-PT-05", "15777000", "Prediabetes"])

    medications: list[list[str]] = [
        ["2020-03-10T23:30:00Z", "", "ALT-PT-00", "860975", "24 HR Metformin hydrochloride 500 MG", "1", "44054006", "Diabetes"],
        ["2020-03-10T23:30:00Z", "", "ALT-PT-01", "860975", "24 HR Metformin hydrochloride 500 MG", "1", "44054006", "Diabetes"],
        ["2021-05-01T10:00:00Z", "", "ALT-PT-01", "860975", "24 HR Metformin hydrochloride 500 MG", "1", "44054006", "Diabetes"],
    ]
    for i in range(2, 14):
        medications.append(
            ["2020-05-01T12:00:00Z", "", f"ALT-PT-{i:02d}", "860975", "24 HR Metformin hydrochloride 500 MG", "1", "44054006", "Diabetes"]
        )
    # One unmapped medication code (must be accepted with mapping_status='unmapped')
    medications.append(["2020-08-01T10:00:00Z", "", "ALT-PT-14", "999888777", "SyntheticCompound Beta 5 MG", "1", "", ""])

    observations: list[list[str]] = [
        # ALT-PT-00: qualifying strictly after (2020-03-11 > 2020-03-10)
        ["2020-03-11T00:05:00Z", "ALT-PT-00", "4548-4", "HbA1c", "6.1", "%", "numeric"],
        # ALT-PT-01: high HbA1c after later dose, but excluded because earliest dose was at age 17
        ["2021-06-01T10:00:00Z", "ALT-PT-01", "4548-4", "HbA1c", "7.0", "%", "numeric"],
        # ALT-PT-02: exact 5.7 -> excluded from strictly > 5.7
        ["2020-06-01T10:00:00Z", "ALT-PT-02", "4548-4", "HbA1c", "5.7", "%", "numeric"],
        # ALT-PT-03: same calendar day -> excluded from strictly after
        ["2020-05-01T23:55:00Z", "ALT-PT-03", "4548-4", "HbA1c", "6.6", "%", "numeric"],
        # ALT-PT-04: multiple qualifying observations + exact duplicate -> counted ONCE
        ["2020-06-01T10:00:00Z", "ALT-PT-04", "4548-4", "HbA1c", "6.3", "%", "numeric"],
        ["2020-06-01T10:00:00Z", "ALT-PT-04", "4548-4", "HbA1c", "6.3", "%", "numeric"],
        ["2020-07-01T10:00:00Z", "ALT-PT-04", "4548-4", "HbA1c", "7.2", "%", "numeric"],
    ]
    # ALT-PT-05 through ALT-PT-12 (8 patients -> 1 + 1 + 8 = 10 total qualifying!)
    for i in range(5, 13):
        observations.append(["2020-06-15T10:00:00Z", f"ALT-PT-{i:02d}", "4548-4", "HbA1c", "6.0", "%", "numeric"])
    # ALT-PT-13: qualifying lab but no T2D diagnosis
    observations.append(["2020-06-15T10:00:00Z", "ALT-PT-13", "4548-4", "HbA1c", "6.9", "%", "numeric"])
    # One incompatible eGFR unit (must be quarantined)
    observations.append(["2020-06-15T10:00:00Z", "ALT-PT-14", "33914-3", "eGFR", "70", "mL/min", "numeric"])

    _write_csv(target_dir / "patients.csv", PATIENT_HEADERS, patients)
    _write_csv(target_dir / "conditions.csv", CONDITION_HEADERS, conditions)
    _write_csv(target_dir / "medications.csv", MEDICATION_HEADERS, medications)
    _write_csv(target_dir / "observations.csv", OBSERVATION_HEADERS, observations)
