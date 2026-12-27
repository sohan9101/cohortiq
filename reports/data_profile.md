# CohortIQ — Phase 0 Aggregate Data Profiling Report

- **Generated (UTC):** `2026-12-27T15:28:05.001477+00:00`
- **Profiling engine:** `stdlib_streaming`
- **DuckDB version:** `None`
- **Python version:** `3.11.5`
- **Memory limit / threads:** `streaming_low_mem` / `1`
- **Total runtime:** `95.272 s`
- **Peak process RSS:** `122.9 MB`

> Privacy notice: This report contains aggregate counts, schemas, format masks, and clinical terminology only. No raw patient rows, names, addresses, identifiers, or individual dates are included.

## Row Counts and File Sizes

| Dataset | File | Size (MB) | Expected | Actual | Diff | Exact Duplicates | Runtime (s) |
|---|---|---:|---:|---:|---:|---:|---:|
| `patients` | `patients.csv` | 0.99 | 3,539 | 3,539 | +0 | 0 | 0.47 |
| `conditions` | `conditions.csv` | 4.31 | 35,874 | 35,874 | +0 | 0 | 1.29 |
| `medications` | `medications.csv` | 86.90 | 371,210 | 371,210 | +0 | 0 | 26.76 |
| `observations` | `observations.csv` | 232.94 | 1,480,409 | 1,480,409 | +0 | 1,249 | 66.73 |

## Patient Referential Integrity

| Dataset | FK Column | Total Rows | Missing FK | Matched | Orphan Rows | Distinct FK Patients | Distinct Orphan Patients |
|---|---|---:|---:|---:|---:|---:|---:|
| `conditions` | `PATIENT` | 35,874 | 0 | 35,874 | 0 | 3,535 | 0 |
| `medications` | `PATIENT` | 371,210 | 0 | 371,210 | 0 | 3,447 | 0 |
| `observations` | `PATIENT` | 1,480,409 | 0 | 1,480,409 | 0 | 3,539 | 0 |

## Dataset: `patients` (`patients.csv`)

| Column | Inferred Type | Missing | Missing % | Distinct | Padded WS | Sentinel Strings |
|---|---|---:|---:|---:|---:|---:|
| `Id` | `VARCHAR` | 0 | 0.00% | 3,539 | 0 | 0 |
| `BIRTHDATE` | `DATE` | 0 | 0.00% | 1,947 | 0 | 0 |
| `DEATHDATE` | `DATE` | 2,000 | 56.51% | 1,474 | 0 | 0 |
| `SSN` | `VARCHAR` | 0 | 0.00% | 3,532 | 0 | 0 |
| `DRIVERS` | `VARCHAR` | 55 | 1.55% | 3,424 | 0 | 0 |
| `PASSPORT` | `VARCHAR` | 104 | 2.94% | 3,435 | 0 | 0 |
| `PREFIX` | `VARCHAR` | 60 | 1.70% | 3 | 0 | 0 |
| `FIRST` | `VARCHAR` | 0 | 0.00% | 2,212 | 0 | 0 |
| `LAST` | `VARCHAR` | 0 | 0.00% | 629 | 0 | 0 |
| `SUFFIX` | `VARCHAR` | 3,477 | 98.25% | 3 | 0 | 0 |
| `MAIDEN` | `VARCHAR` | 2,424 | 68.49% | 491 | 0 | 0 |
| `MARITAL` | `VARCHAR` | 292 | 8.25% | 2 | 0 | 0 |
| `RACE` | `VARCHAR` | 0 | 0.00% | 5 | 0 | 0 |
| `ETHNICITY` | `VARCHAR` | 0 | 0.00% | 2 | 0 | 0 |
| `GENDER` | `VARCHAR` | 0 | 0.00% | 2 | 0 | 0 |
| `BIRTHPLACE` | `VARCHAR` | 0 | 0.00% | 424 | 0 | 0 |
| `ADDRESS` | `VARCHAR` | 0 | 0.00% | 3,539 | 0 | 0 |
| `CITY` | `VARCHAR` | 0 | 0.00% | 322 | 0 | 0 |
| `STATE` | `VARCHAR` | 0 | 0.00% | 1 | 0 | 0 |
| `COUNTY` | `VARCHAR` | 0 | 0.00% | 14 | 0 | 0 |
| `ZIP` | `BIGINT` | 1,660 | 46.91% | 270 | 0 | 0 |
| `LAT` | `DOUBLE` | 0 | 0.00% | 3,539 | 0 | 0 |
| `LON` | `DOUBLE` | 0 | 0.00% | 3,539 | 0 | 0 |
| `HEALTHCARE_EXPENSES` | `DOUBLE` | 0 | 0.00% | 3,539 | 0 | 0 |
| `HEALTHCARE_COVERAGE` | `DOUBLE` | 0 | 0.00% | 3,386 | 0 | 0 |

- **Patient ID check (`Id`):** unique PK = `True`, missing = `0`, duplicate values = `0`, UUID-formatted = `3,539`, non-UUID = `0`

### Date / Timestamp Formats

| Column | Non-Missing | ISO Date | ISO DT (Z) | ISO DT (Offset) | ISO DT (Naive) | Other | Invalid | Year Range |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `BIRTHDATE` | 3,539 | 3,539 | 0 | 0 | 0 | 0 | 0 | 1911–2003 |
| `DEATHDATE` | 1,539 | 1,539 | 0 | 0 | 0 | 0 | 0 | 1916–2021 |

## Dataset: `conditions` (`conditions.csv`)

| Column | Inferred Type | Missing | Missing % | Distinct | Padded WS | Sentinel Strings |
|---|---|---:|---:|---:|---:|---:|
| `START` | `DATE` | 0 | 0.00% | 17,396 | 0 | 0 |
| `STOP` | `DATE` | 22,007 | 61.35% | 7,770 | 0 | 0 |
| `PATIENT` | `VARCHAR` | 0 | 0.00% | 3,535 | 0 | 0 |
| `ENCOUNTER` | `VARCHAR` | 0 | 0.00% | 31,091 | 0 | 0 |
| `CODE` | `BIGINT` | 0 | 0.00% | 152 | 0 | 0 |
| `DESCRIPTION` | `VARCHAR` | 0 | 0.00% | 152 | 0 | 0 |

### Date / Timestamp Formats

| Column | Non-Missing | ISO Date | ISO DT (Z) | ISO DT (Offset) | ISO DT (Naive) | Other | Invalid | Year Range |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `START` | 35,874 | 35,874 | 0 | 0 | 0 | 0 | 0 | 1912–2021 |
| `STOP` | 13,867 | 13,867 | 0 | 0 | 0 | 0 | 0 | 1912–2021 |

- **Chronology check:** `STOP < START` (calendar date) = `0`, `STOP < START` (timestamp) = `0`

## Dataset: `medications` (`medications.csv`)

| Column | Inferred Type | Missing | Missing % | Distinct | Padded WS | Sentinel Strings |
|---|---|---:|---:|---:|---:|---:|
| `START` | `TIMESTAMPTZ` | 0 | 0.00% | 162,803 | 0 | 0 |
| `STOP` | `TIMESTAMPTZ` | 11,819 | 3.18% | 156,384 | 0 | 0 |
| `PATIENT` | `VARCHAR` | 0 | 0.00% | 3,447 | 0 | 0 |
| `PAYER` | `VARCHAR` | 0 | 0.00% | 10 | 0 | 0 |
| `ENCOUNTER` | `VARCHAR` | 0 | 0.00% | 176,936 | 0 | 0 |
| `CODE` | `BIGINT` | 0 | 0.00% | 161 | 0 | 0 |
| `DESCRIPTION` | `VARCHAR` | 0 | 0.00% | 164 | 0 | 0 |
| `BASE_COST` | `DOUBLE` | 0 | 0.00% | 65,554 | 0 | 0 |
| `PAYER_COVERAGE` | `DOUBLE` | 0 | 0.00% | 48,007 | 0 | 0 |
| `DISPENSES` | `BIGINT` | 0 | 0.00% | 987 | 0 | 0 |
| `TOTALCOST` | `DOUBLE` | 0 | 0.00% | 92,501 | 0 | 0 |
| `REASONCODE` | `BIGINT` | 83,270 | 22.43% | 40 | 0 | 0 |
| `REASONDESCRIPTION` | `VARCHAR` | 83,270 | 22.43% | 40 | 0 | 0 |

### Date / Timestamp Formats

| Column | Non-Missing | ISO Date | ISO DT (Z) | ISO DT (Offset) | ISO DT (Naive) | Other | Invalid | Year Range |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `START` | 371,210 | 0 | 371,210 | 0 | 0 | 0 | 0 | 1912–2021 |
| `STOP` | 359,391 | 0 | 359,391 | 0 | 0 | 0 | 0 | 1912–2021 |

- **Chronology check:** `STOP < START` (calendar date) = `70`, `STOP < START` (timestamp) = `70`

## Dataset: `observations` (`observations.csv`)

| Column | Inferred Type | Missing | Missing % | Distinct | Padded WS | Sentinel Strings |
|---|---|---:|---:|---:|---:|---:|
| `DATE` | `TIMESTAMPTZ` | 0 | 0.00% | 123,879 | 0 | 0 |
| `PATIENT` | `VARCHAR` | 0 | 0.00% | 3,539 | 0 | 0 |
| `ENCOUNTER` | `VARCHAR` | 69,531 | 4.70% | 100,812 | 0 | 0 |
| `CODE` | `VARCHAR` | 0 | 0.00% | 155 | 0 | 0 |
| `DESCRIPTION` | `VARCHAR` | 0 | 0.00% | 167 | 0 | 0 |
| `VALUE` | `VARCHAR` | 0 | 0.00% | 9,097 | 0 | 0 |
| `UNITS` | `VARCHAR` | 51,831 | 3.50% | 39 | 0 | 1,539 |
| `TYPE` | `VARCHAR` | 0 | 0.00% | 2 | 0 | 0 |

### Date / Timestamp Formats

| Column | Non-Missing | ISO Date | ISO DT (Z) | ISO DT (Offset) | ISO DT (Naive) | Other | Invalid | Year Range |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `DATE` | 1,480,409 | 0 | 1,480,409 | 0 | 0 | 0 | 0 | 1911–2021 |

## Clinical Finding: Metformin Medications

- **Total rows matching `%metformin%`:** 28,065
- **Distinct patients:** 215
- **Combination-product rows (`/` in description):** 0
- **Codes with >1 description across medications table:** 0

| RxNorm Code | Description | Rows | Distinct Patients | Missing START | Missing STOP | Combo |
|---|---|---:|---:|---:|---:|---|
| `860975` | 24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet | 28,065 | 215 | 0 | 215 | no |

## Clinical Finding: Diabetes Diagnoses

- **Target SNOMED `44054006` present:** `True`
- **Target code rows:** 382
- **Target code distinct patients:** 382

| System | Code | Description | Rows | Distinct Patients |
|---|---|---|---:|---:|
| `<NO_SYSTEM_COL>` | `15777000` | Prediabetes | 1,516 | 1,516 |
| `<NO_SYSTEM_COL>` | `44054006` | Diabetes | 382 | 382 |
| `<NO_SYSTEM_COL>` | `127013003` | Diabetic renal disease (disorder) | 234 | 234 |
| `<NO_SYSTEM_COL>` | `80394007` | Hyperglycemia (disorder) | 203 | 203 |
| `<NO_SYSTEM_COL>` | `368581000119106` | Neuropathy due to type 2 diabetes mellitus (disorder) | 139 | 139 |
| `<NO_SYSTEM_COL>` | `422034002` | Diabetic retinopathy associated with type II diabetes mellitus (disorder) | 111 | 111 |
| `<NO_SYSTEM_COL>` | `1551000119108` | Nonproliferative diabetic retinopathy due to type 2 diabetes mellitus (disorder) | 66 | 66 |
| `<NO_SYSTEM_COL>` | `90781000119102` | Microalbuminuria due to type 2 diabetes mellitus (disorder) | 35 | 35 |
| `<NO_SYSTEM_COL>` | `97331000119101` | Macular edema and retinopathy due to type 2 diabetes mellitus (disorder) | 32 | 32 |
| `<NO_SYSTEM_COL>` | `1501000119109` | Proliferative diabetic retinopathy due to type II diabetes mellitus (disorder) | 25 | 25 |
| `<NO_SYSTEM_COL>` | `157141000119108` | Proteinuria due to type 2 diabetes mellitus (disorder) | 1 | 1 |
| `<NO_SYSTEM_COL>` | `427089005` | Diabetes from Cystic Fibrosis | 1 | 1 |
| `<NO_SYSTEM_COL>` | `60951000119105` | Blindness due to type 2 diabetes mellitus (disorder) | 1 | 1 |

## Clinical Finding: HbA1c and Observation Units

- **Distinct observation codes:** 155
- **Codes with multiple descriptions:** 21
- **Codes with multiple units:** 5
- **HbA1c missing units:** 0
- **HbA1c padded-whitespace units:** 0

| Code | Description | Units (Raw) | Type | Rows | Distinct Patients | Missing Val | Numeric Val | Non-Numeric | Min | Median | Max |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `4548-4` | Hemoglobin A1c/Hemoglobin.total in Blood | `%` | `numeric` | 31,234 | 1,786 | 0 | 31,234 | 0 | 2.3 | 5.4 | 9.6 |

### Observation Codes With Multiple Unit Variants

| Code | Descriptions | Units (row count) |
|---|---|---|
| `33914-3` | Estimated Glomerular Filtration Rate; Glomerular filtration rate/1.73 sq M.predicted | `mL/min/{1.73_m2}` (17,164), `mL/min` (14,640) |
| `6768-6` | Alkaline Phosphatase; Alkaline phosphatase [Enzymatic activity/volume] in Serum or Plasma | `U/L` (14,574), `[iU]/L` (10) |
| `1742-6` | ALT (Elevated); Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma | `U/L` (14,574), `[iU]/L` (10) |
| `1920-8` | AST (Elevated); Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma | `U/L` (14,574), `[iU]/L` (10) |
| `10834-0` | Globulin; Globulin [Mass/volume] in Serum by calculation | `g/L` (12,773), `g/dL` (10) |

