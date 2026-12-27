# CohortIQ — Phase 1 ETL Reconciliation Report

- **Run ID:** `3c6db7523a4c47b595715f012940a02c`
- **Schema version:** `1.0.0`
- **Status:** `completed`
- **Generated (UTC):** `2026-12-27T17:21:59.033176+00:00`
- **Runtime:** `101.658 s`
- **Peak RSS:** `166.18 MB`
- **Database size:** `821.77 MB`
- **Pseudonym key source:** `generated_local_key_file`
- **All tables reconciled:** `True`

> Privacy notice: This aggregate report contains no individual records, original patient IDs, birth dates, pseudonymous tokens, or raw source error text. Pseudonymization inside the restricted local SQLite warehouse is NOT equivalent to complete anonymization.

## Source vs Accepted / Rejected / Duplicate Reconciliation

| Table | Source Rows | Accepted | Rejected | Duplicates Removed | Corrected (subset of Accepted) | Reconciled |
|---|---:|---:|---:|---:|---:|---|
| `patients` | 3,539 | 3,539 | 0 | 0 | 0 | `True` |
| `conditions` | 35,874 | 35,874 | 0 | 0 | 0 | `True` |
| `medications` | 371,210 | 371,210 | 0 | 0 | 70 | `True` |
| `observations` | 1,480,409 | 1,464,520 | 14,640 | 1,249 | 8,500 | `True` |
| **Total** | **1,891,032** | **1,875,143** | **14,640** | **1,249** | **8,570** | **`True`** |

## Audit Event Breakdown (Aggregate)

| Table | Disposition | Reason Code | Count |
|---|---|---|---:|
| `medications` | `corrected` | `STOP_BEFORE_START` | 70 |
| `observations` | `corrected` | `UNIT_CONVERTED` | 40 |
| `observations` | `corrected` | `UNIT_SENTINEL_NULL` | 1,539 |
| `observations` | `duplicate_removed` | `EXACT_DUPLICATE_ROW` | 1,249 |
| `observations` | `quarantined` | `INCOMPATIBLE_UNIT_EGFR_ML_MIN` | 14,640 |
| `observations` | `redacted` | `NON_ALLOWLISTED_TEXT_VALUE` | 8,460 |

## Medication Terminology Coverage

- **Row coverage (mapped + ingredient match):** `99.26%` (368,475 mapped, 0 ingredient-matched, 2,735 unmapped)
- **Code coverage:** `83.85%` (135 mapped vs 26 unmapped)
- **Metformin rows:** 28,065 (combination products: 0)

## Laboratory Unit Conversions & Quarantines

- **Total unit conversions:** 40
- **Total quarantined unit rows:** 14,640
- **Literal `'null'` unit sentinels normalized:** 1,539
- **Text observation values redacted:** 8,460
- **HbA1c values flagged `< 4.0%` (preserved unclipped):** 9,908

| Code | From | To | Count |
|---|---|---|---:|
| `1742-6` | `[iU]/L` | `U/L` | 10 |
| `1920-8` | `[iU]/L` | `U/L` | 10 |
| `10834-0` | `g/dL` | `g/L` | 10 |
| `6768-6` | `[iU]/L` | `U/L` | 10 |

| Code | Unit | Reason Code | Count |
|---|---|---|---:|
| `33914-3` | `mL/min` | `INCOMPATIBLE_UNIT_EGFR_ML_MIN` | 14,640 |

## Integrity & Privacy Validation

- **SQLite `integrity_check`:** `ok`
- **Foreign key violations:** `0`
- **Raw patient UUIDs found in warehouse:** `0`
- **Excluded identifier columns present:** `[]`

