"""Central configuration and dataset metadata for CohortIQ."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "raw"
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "reports"
DEFAULT_WAREHOUSE_PATH = PROJECT_ROOT / "data" / "processed" / "cohortiq.db"

# Research question terminology constants (never hardcode patient IDs or answers).
TYPE2_DIABETES_SNOMED_CODE = "44054006"
HBA1C_LOINC_CODE = "4548-4"
HBA1C_THRESHOLD_PERCENT = 5.7
MIN_AGE_YEARS = 18


@dataclass(frozen=True)
class DatasetSpec:
    """Expected metadata for a raw synthetic clinical CSV dataset."""

    name: str
    filename: str
    expected_rows: int
    id_column: str
    is_patient_table: bool = False
    date_columns: tuple[str, ...] = ()


DATASET_SPECS: tuple[DatasetSpec, ...] = (
    DatasetSpec(
        name="patients",
        filename="patients.csv",
        expected_rows=3_539,
        id_column="Id",
        is_patient_table=True,
        date_columns=("BIRTHDATE", "DEATHDATE"),
    ),
    DatasetSpec(
        name="conditions",
        filename="conditions.csv",
        expected_rows=35_874,
        id_column="PATIENT",
        date_columns=("START", "STOP"),
    ),
    DatasetSpec(
        name="medications",
        filename="medications.csv",
        expected_rows=371_210,
        id_column="PATIENT",
        date_columns=("START", "STOP"),
    ),
    DatasetSpec(
        name="observations",
        filename="observations.csv",
        expected_rows=1_480_409,
        id_column="PATIENT",
        date_columns=("DATE",),
    ),
)

# Column names that are treated as directly identifying / sensitive and must never
# have raw values printed or exported in profiling reports.
SENSITIVE_COLUMN_NAMES: frozenset[str] = frozenset(
    {
        "ID",
        "PATIENT",
        "BIRTHDATE",
        "DEATHDATE",
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "ADDRESS",
        "ZIP",
        "FIPS",
        "LAT",
        "LON",
    }
)
