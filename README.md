# CohortIQ

Privacy-first clinical data engineering and research platform built on **Python 3.11 and SQLite** (zero third-party runtime dependencies required for Phase 0 and Phase 1).

CohortIQ transforms four raw synthetic clinical CSV datasets (`patients.csv`, `conditions.csv`, `medications.csv`, `observations.csv`) into a standardized, privacy-protected, reconciled, and queryable SQLite clinical data warehouse.

## Architecture Decision

Following repeated PyPI download timeouts (`8.3 kB/s`) during Phase 0, CohortIQ standardized on **Python 3.11 + stdlib `sqlite3`** (`csv`, `sqlite3`, `datetime`, `decimal`, `hashlib`, `hmac`, `secrets`, `pathlib`, `argparse`, `json`, `unittest`) as the sole runtime and testing stack. Obsolete DuckDB profiler code was removed in Phase 2.1 (historical decision preserved in `AI_LOG.md`).

## Project Status

- **Phase 0 (Complete):** Modular scaffold, privacy-safe aggregate profiler, and profiling reports (`reports/data_profile.*`).
- **Phase 1 (Complete):** Streaming ETL, terminology & unit normalization, exact row deduplication, HMAC-SHA256 pseudonymization, SQLite warehouse with enforced foreign keys and indexes, full audit/reconciliation, and `unittest` suite.
- **Phase 2 (Complete — awaiting review):** Parameterized clinical research query engine, exact calendar-aware age calculation, centralized `k >= 10` privacy guard, five presets, independent raw-CSV verifier (100% set agreement), and 32 passing unit tests.
- **Next Phase (Pending approval):** Researcher API and frontend dashboard.

## Directory Structure

```text
CohortIQ/
├── .gitignore
├── AI_LOG.md
├── README.md
├── pyproject.toml
├── requirements.txt
├── data/                        # Gitignored — never committed
│   ├── raw/                     # Raw synthetic CSV inputs
│   ├── processed/               # Published SQLite warehouse (cohortiq.db)
│   └── secrets/                 # Ignored local HMAC key (auto-generated once)
├── reports/
│   ├── data_profile.json / .md  # Phase 0 privacy-safe aggregate profiling reports
│   ├── etl_summary.json / .md   # Phase 1 privacy-safe reconciliation reports
│   └── private/                 # Gitignored — restricted artifacts
├── scripts/
│   ├── profile_data.py          # Phase 0 profiler CLI
│   └── run_pipeline.py          # Phase 1 ETL pipeline CLI
├── src/
│   └── cohortiq/
│       ├── __init__.py
│       ├── config.py            # Shared paths, dataset expectations, terminology constants
│       ├── profiler.py          # Stdlib profiler entry point, memory helper, report & privacy guard
│       ├── profiler_stdlib.py   # Streaming CSV + SQLite temp-dedup profiling engine
│       ├── etl/
│       │   ├── privacy.py       # HMAC-SHA256 pseudonyms, allowlists, report guards
│       │   ├── validation.py    # Header, date/timestamp, decimal, int validators
│       │   ├── normalization.py # Medication RxNorm + lab unit normalizers
│       │   ├── audit.py         # Audit event writer, reconciliation, report renderer
│       │   ├── ingestion.py     # Streaming CSV loaders + disk-backed dedup
│       │   └── pipeline.py      # End-to-end orchestration + atomic publish
│       ├── warehouse/
│       │   ├── schema.py        # SQLite DDL + indexes
│       │   └── database.py      # Connection lifecycle, integrity check, atomic swap
│       ├── api/                 # Placeholder (deferred)
│       └── dashboard/           # Placeholder (deferred)
└── tests/
    ├── test_ingestion.py
    ├── test_normalization.py
    ├── test_privacy.py
    ├── test_pipeline.py
    └── test_profiler.py
```

## Exact Commands

```powershell
# Run all unit tests (stdlib unittest, zero external dependencies)
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Run Phase 0 profiling
.\.venv\Scripts\python.exe scripts\profile_data.py --data-dir data\raw --output-dir reports

# Run Phase 1 ETL pipeline (atomic temp build -> validate -> publish)
.\.venv\Scripts\python.exe scripts\run_pipeline.py --data-dir data\raw --db-path data\processed\cohortiq.db

# Phase 2 Clinical Research Query Engine (read-only warehouse access)
.\.venv\Scripts\python.exe scripts\run_research.py --list-presets
.\.venv\Scripts\python.exe scripts\run_research.py --db-path data\processed\cohortiq.db --preset mandatory --explain-plan
.\.venv\Scripts\python.exe scripts\run_research.py --db-path data\processed\cohortiq.db --verify-independent --raw-dir data\raw
.\.venv\Scripts\python.exe scripts\run_research.py --db-path data\processed\cohortiq.db --query-json '{"diagnosis_code":"44054006"}'
```

## Phase 2 Clinical Research Semantics & Privacy

- **Mandatory research question:** Distinct patients aged ≥ 18 on their earliest valid metformin `START` calendar date, with type 2 diabetes (`44054006`, any date), and at least one HbA1c (`4548-4`, `%`) strictly `> 5.7` on a calendar date strictly after their first metformin date.
- **Calendar-aware age calculation:** `year(event) - year(birth) - (1 if MM-DD(event) < MM-DD(birth) else 0)` (no `/365` or `/365.25` approximation). **Leap-day policy (March 1 rule):** patients born on Feb 29 advance to the next integer age on March 1 in non-leap years and Feb 29 in leap years.
- **Independent verification:** `src/cohortiq/research/independent_verify.py` streams all four raw CSVs independently (without importing `cohort.py`, `query_builder.py`, `normalization.py`, or `validation.py`) and compares eligible sets internally without exposing IDs.
- **Query validation & SQL safety:** Only allowlisted operators (`>`, `>=`, `<`, `<=`, `=`), validated finite thresholds, medication requirement for age/temporal filters, 100% bound `?` parameters, read-only SQLite connection (`mode=ro`), and explicit rejection of individual-targeting/raw-SQL keys.
- **Minimum cohort threshold (`k >= 10`) & differencing risk:** Counts `0..9` return an identical generic suppressed response (`status="suppressed"`, `count=null`). Threshold suppression alone does **not** guarantee anonymity — repeated overlapping queries can enable **differencing attacks** by subtraction. Future mitigations include query-history auditing, complementary suppression, minimum cohort-overlap controls, and differential-privacy budgets.


## Privacy & Data Governance Notice

- Raw CSVs, SQLite databases (`data/processed/`), secret HMAC keys (`data/secrets/`), virtual environments, `.env*`, and `reports/private/` are excluded via `.gitignore`.
- Direct identifiers (`SSN`, `DRIVERS`, `PASSPORT`, names, `ADDRESS`, `CITY`, `COUNTY`, `ZIP`, `LAT`, `LON`, `ENCOUNTER`, `PAYER`, financial columns) are excluded via explicit column allowlists.
- `patients.Id` / `PATIENT` is replaced with a stable, domain-separated **HMAC-SHA256 pseudonym** (`pt_<sha256>`) using a persistent local secret key (`COHORTIQ_HMAC_KEY` env var or ignored `data/secrets/cohortiq_hmac.key`).
- **Pseudonymization is NOT equivalent to complete anonymization.** `patients.birth_date` is retained only inside the restricted local SQLite warehouse for exact age calculations and must never be exposed in public reports or researcher APIs.
- Public aggregate reports (`reports/etl_summary.*`, `reports/data_profile.*`) are guarded by regex checks blocking UUIDs, SSNs, and pseudonymous tokens.
- Free-text/sensitive text observations are redacted to `NULL` unless explicitly allowlisted.
