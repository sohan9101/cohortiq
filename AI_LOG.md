# CohortIQ — AI Engineering Log

## Phase 0: Project Initialization and Data Exploration (2026-12-27)

### Work Performed
1. **Workspace & Environment Inspection**
   - Confirmed existing `.git` repo (`main` branch, initial commit `2a482ac`), `.gitignore`, `.venv` (Python `3.11.5`, 64-bit AMD64 Windows, `pip 23.2.1`, `setuptools 65.5.0`), and all four raw CSV files in `data/raw/` (~325.14 MB total).
   - Verified no third-party packages are currently installed in `.venv`. Global Python `3.11.5` does not have `duckdb` or `pytest`.
2. **Project Scaffolding & Privacy Hardening**
   - Extended `.gitignore` to exclude SQLite/DB files, build/coverage artifacts, keys/certs, and temporary files while preserving exclusions for `data/`, `*.csv`, `*.parquet`, `*.duckdb*`, `.venv/`, `.env*`, and `reports/private/`.
   - Created modular Python package under `src/cohortiq/` (`config.py`, `profiler.py`, `profiler_stdlib.py`, plus placeholders for `etl/`, `warehouse/`, `api/`, `dashboard/`), `scripts/profile_data.py`, `pyproject.toml`, `requirements.txt`, `README.md`, and `tests/test_profiler.py`.
3. **Incremental Dependency Installation Attempt**
   - Full `requirements.txt` installation failed initially because `duckdb<2.0.0,>=1.1.0` could not be resolved before network timeouts.
   - Switched to incremental Phase 0 installation (`duckdb` and `pytest` only). PyPI resolved `duckdb-2.0.1-cp311-cp311-win_amd64.whl` (16.1 MB) and `pytest-9.2.0`, but the download timed out after 12m41s at `3.8/16.1 MB` (`8.3 kB/s`, `ReadTimeoutError`).
   - Avoided repeated downloads per hackathon deadline constraints; implemented a streaming Python standard-library + SQLite temp-disk fallback engine (`profiler_stdlib.py`) that enforces identical privacy rules while keeping DuckDB as the default primary engine once installed.
4. **Full Dataset Profiling (Privacy-Safe)**
   - Executed `scripts/profile_data.py --data-dir data/raw --output-dir reports` across all four CSVs (1,891,032 total rows).
   - Runtime: `95.27 s`; Peak RSS: `122.9 MB` (well within 8 GB RAM budget).
   - Outputs written: `reports/data_profile.json` and `reports/data_profile.md` (both passed the automated UUID-leak guard).
5. **Bug Fixes Encountered During Phase 0**
   - Fixed Windows 64-bit `ctypes` handle truncation (`0xc0000008`) in `_get_process_memory_mb()` by declaring explicit `restype`/`argtypes` for `GetCurrentProcess` and `GetProcessMemoryInfo`.
   - Set DuckDB session `TimeZone = 'UTC'` in the DuckDB engine path to prevent host timezone (`IST`, UTC+05:30) from shifting calendar dates.
   - Fixed `KeyError: 'other_count'` → `'other_format_count'` in `profiler_stdlib.py` when encountering invalid/non-ISO dates (caught by the synthetic smoke test; did not affect the real dataset run, where all dates were valid ISO formats) and ensured SQLite temp connections close cleanly via `finally`.

### Key Findings (Aggregate Only — Zero PII Exposed)
- **Row counts:** Exact match on all 4 files (`patients`: 3,539; `conditions`: 35,874; `medications`: 371,210; `observations`: 1,480,409). Zero ragged rows.
- **Duplicates:** `observations.csv` has **1,249 exact duplicate rows** (1,249 groups); other three tables have 0.
- **Schema notes:** `conditions.csv` has no `SYSTEM` column; `observations.csv` has no `CATEGORY` column.
- **Patient IDs & integrity:** `patients.Id` is a 100% unique UUID PK (3,539). Zero missing or orphan `PATIENT` references in all three clinical tables.
- **Direct PII / quasi-identifiers in `patients.csv`:** `Id`, `SSN` (3,532 distinct — 7 collisions), `DRIVERS`, `PASSPORT`, `PREFIX`, `FIRST`, `LAST`, `SUFFIX`, `MAIDEN`, `BIRTHDATE`, `DEATHDATE`, `ADDRESS`, `CITY`, `STATE` (single value), `COUNTY`, `ZIP` (1,660 missing, inferred as `BIGINT` — leading-zero risk!), `LAT`, `LON`.
- **Dates/timezones:** Zero invalid dates across all tables. `medications` (START/STOP) and `observations` (DATE) are 100% non-midnight UTC `Z` timestamps (except 2 midnight rows in `medications.START`); local timezone conversion on IST (`UTC+05:30`) would corrupt calendar-day comparisons.
- **Chronology:** `medications.csv` contains **70 rows with `STOP < START`**.
- **Sentinel missing string:** `observations.UNITS` has **1,539 literal `'null'` strings** in addition to 51,831 blank values.
- **Metformin:** Single RxNorm code `860975` (`24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet`), 28,065 rows, 215 distinct patients, 0 missing `START`, 215 missing `STOP`, 0 combination products.
- **Diabetes:** Target SNOMED `44054006` is present (`382` rows, `382` distinct patients) with description `"Diabetes"` (does NOT contain `"type 2"`). Twelve other diabetes/prediabetes/hyperglycemia/complication codes are also present.
- **HbA1c:** Single code/description/unit/type group: `4548-4`, `"Hemoglobin A1c/Hemoglobin.total in Blood"`, `%`, `numeric`, 31,234 rows, 1,786 distinct patients, 0 missing/non-numeric values, all formatted `9.9`, range `2.3`–`9.6%` (`median 5.4%`, `168` rows equal to exactly `5.7`).
- **Multi-unit lab codes (5 total):** `33914-3` (`mL/min/{1.73_m2}` vs `mL/min`), `6768-6` (`U/L` vs `[iU]/L`), `1742-6` (`U/L` vs `[iU]/L`), `1920-8` (`U/L` vs `[iU]/L`), and **`10834-0` Globulin (`g/L` vs `g/dL` — 10× scale difference!)**.
- **Code/description drift:** 21 observation codes have >1 description string (155 codes vs 167 descriptions).

### Decisions Requiring Human Verification Before Phase 1
1. **Dependency installation:** Confirm when a faster network is available to install `duckdb` (2.0.1 or pinned 1.x) and `pytest` into `.venv` before building the DuckDB ETL warehouse. Also confirm whether to stay on `duckdb>=1.1.0` (allows 2.x) or pin `<2.0.0`.
2. **Duplicate observation handling:** Confirm whether the 1,249 exact duplicate rows in `observations.csv` should be deduplicated in the curated silver/gold table while keeping raw counts & row lineage in an audit table (recommended).
3. **`medications.csv` `STOP < START` (70 rows):** Confirm whether to preserve these rows with a data-quality flag (`is_invalid_interval = TRUE`) rather than dropping them (recommended). Note: confirm none affect the earliest metformin `START` date or clearly document handling.
4. **HbA1c low values (`2.3`–`2.4%`):** Confirm retaining all `4548-4` numeric values as-is in the warehouse (no silent clipping/dropping), adding a `clinical_range_flag` if helpful.
5. **De-identification strategy:** Confirm pseudonymization approach for `patients.Id` (e.g., keyed HMAC-SHA256 surrogate `patient_key` with secret salt from `.env`, dropping direct PII columns `SSN`, `DRIVERS`, `PASSPORT`, `FIRST`, `LAST`, `MAIDEN`, `PREFIX`, `SUFFIX`, `ADDRESS`, `LAT`, `LON` from analytics views, preserving `ZIP` as `VARCHAR` / 3-digit prefix or dropping if restricted).
6. **Unit standardization scope:** Confirm converting `10834-0` Globulin `g/dL` → `g/L` (×10) and normalizing `[iU]/L` → `U/L`, while flagging `33914-3` (`mL/min/{1.73_m2}` vs `mL/min`) without assuming unverified BSA conversion.
7. **Diabetes code rule confirmation:** Confirm strict adherence to SNOMED `44054006` for the mandatory research question (do NOT include complication codes like `368581000119106` or `127013003` unless a separate sensitivity analysis is requested).
8. **Git policy for `reports/data_profile.*`:** Confirm whether the privacy-safe aggregate reports in `reports/` should be committed to Git (currently allowed by `.gitignore`, while `reports/private/` is excluded).

### Status
Phase 0 approved with architectural shift to Python 3.11 + SQLite standard library.

---

## Phase 1: Core ETL, Normalization and Privacy Engine (2026-12-27)

### Human-Approved Architectural Decisions
1. **Stack simplification:** Standardized on **Python 3.11 + stdlib `sqlite3`** (no third-party packages required) after repeated PyPI download timeouts (`8.3 kB/s`) for DuckDB/Pytest. Preserved the existing Phase 0 profiler functionality without building a second ETL engine.
2. **Duplicate handling:** Deduplicate exact source-row duplicates in `observations.csv` via a temporary disk-backed BLAKE2b-256 SQLite index (`1,249` removed, audited row-by-row without raw IDs/rows).
3. **Medication chronology:** Preserve valid `START` dates when `STOP < START` (`70` rows), normalize `STOP` to `NULL`, flag `was_stop_corrected = 1`, and audit.
4. **HbA1c preservation:** Retain all valid low HbA1c values (`2.3–2.4%`, `9,908` rows `< 4.0%`) unclipped with `clinical_range_flag = 'below_typical_clinical_range'`.
5. **Lab units:** Normalize `[iU]/L -> U/L` (`6768-6`, `1742-6`, `1920-8`), convert Globulin `10834-0` `g/dL -> g/L` using exact `Decimal('10')`, quarantine incompatible eGFR `33914-3` `mL/min` (`14,640` rows), normalize literal `'null'` unit sentinels to SQL `NULL` (`1,539` rows).
6. **Pseudonymization & allowlists:** Keyed HMAC-SHA256 pseudonyms with domain separation (`COHORTIQ_HMAC_KEY` env or auto-generated ignored `data/secrets/cohortiq_hmac.key`), explicit warehouse allowlists excluding direct identifiers/geography/encounter/payer/financial fields, and `birth_date` retained only inside the restricted local warehouse. Explicitly documented that pseudonymization is not complete anonymization.
7. **Text observation privacy:** Allowlisted 27 standardized clinical categorical LOINC codes; redacted non-allowlisted / sensitive free-text values (`8,460` rows across 11 codes including Cause of Death, ECG free text, Symptoms, HIV status, Sexual orientation, Abuse status, Housing status) to `NULL` with audit events.

### Work Performed
- Implemented `src/cohortiq/warehouse/schema.py` and `src/cohortiq/warehouse/database.py` (6 normalized tables, FK enforcement, indexes built post-load, `integrity_check`, `foreign_key_check`, atomic temp-to-target `os.replace()` publish).
- Implemented `src/cohortiq/etl/privacy.py`, `validation.py`, `normalization.py`, `audit.py`, `ingestion.py`, `pipeline.py`, and `scripts/run_pipeline.py`.
- Inspected the full local medication vocabulary (161 RxNorm codes / 164 description pairs) and mapped 135 verified codes (`99.26%` row coverage, `83.85%` code coverage), leaving 26 brand-only/multi-ingredient entries explicitly unmapped and audited rather than guessed.
- Replaced `pytest` import in `tests/test_profiler.py` with stdlib `unittest` and added `tests/test_ingestion.py`, `tests/test_normalization.py`, `tests/test_privacy.py`, and `tests/test_pipeline.py` (18 tests total).
- Executed full `unittest` suite (`18/18` passed in `0.450 s`) before running the full pipeline on `data/raw/`.
- Executed full ETL pipeline (`1,891,032` source rows = `1,875,143` accepted + `14,640` rejected/quarantined + `1,249` duplicates; `8,570` corrected subset rows; `101.66 s`; `166.18 MB` peak RSS; `821.77 MB` SQLite DB).

### Actual AI Mistakes / Issues Caught & Fixed
1. **Windows 64-bit `ctypes` handle bug (Phase 0):** Initial `_get_process_memory_mb()` lacked `restype`/`argtypes`, causing `OSError 0xc0000008`. Fixed with explicit `ctypes.wintypes.HANDLE` declarations.
2. **Stdlib profiler `KeyError: 'other_count'` (Phase 0):** Caught by synthetic smoke test; fixed to `'other_format_count'` and added `finally`-guarded SQLite connection closing.
3. **`test_profiler.py` left importing `pytest` (Phase 1):** First `unittest discover` run failed on `test_profiler.py` importing `pytest`; converted to stdlib `unittest` so all 18 tests run with zero external dependencies.
4. **Corrected-row overlap note (Phase 1):** In `observations`, `1,539` Cause of Death (`69453-9`) rows received *both* `UNIT_SENTINEL_NULL` and `NON_ALLOWLISTED_TEXT_VALUE` redaction events (`40 + 1,539 + 8,460 = 10,039` events across `8,500` unique accepted rows). Both reconciliation and event counts are exact.

### Remaining Limitations & Decisions Pending Review
- **Database file size (`821.77 MB`):** Driven by repeating the 67-char `pt_<64-hex>` pseudonym string across 1.87M rows plus four composite indexes on `observations` (and single-file `DELETE` journal). Fast to query and portable, though an internal integer `patient_id` surrogate or 128-bit pseudonym would reduce disk size if needed later.
- **26 unmapped medication codes (`2,735` rows, `0.74%`):** Brand-only contraceptive packs and complex multi-ingredient formulations left unmapped intentionally to avoid guessing.
- **14,640 quarantined eGFR (`mL/min`) rows:** Excluded from analytical `observations` pending human decision if BSA-based conversion is ever authorized.
- **No date shifting yet:** Intentionally deferred per Phase 1 instructions.
- **No research query engine, API, or frontend yet:** Stopped after Phase 1 awaiting human review.

---

## Phase 2: Clinical Research Query Engine (2026-12-27)

### Work Performed
1. **Research package (`src/cohortiq/research/`):**
   - `models.py` — `CohortQuerySpec` dataclass with strict validation, allowlisted operators (`>`, `>=`, `<`, `<=`, `=`), temporal relations (`after`, `before`, `any`), medication requirement for age/temporal filters, and explicit rejection of individual-targeting/raw-SQL keys.
   - `privacy_guard.py` — Centralized `k >= 10` cohort threshold guard returning an identical generic suppressed response (`status='suppressed'`, `count=None`) for counts `0..9`, plus UUID/SSN/pseudonym/secret-key/field-label output guards and generic DB error masking.
   - `query_builder.py` — Parameterized SQLite SQL compiler using CTEs, `EXISTS` (zero row multiplication), normalized `is_metformin = 1`, exact calendar-aware age arithmetic (March 1 leap-day policy), and safe textual cohort explanations (no unsafe funnel subtraction counts).
   - `cohort.py` — Read-only SQLite execution (`mode=ro`) with sanitized error handling and `EXPLAIN QUERY PLAN` support.
   - `presets.py` — Five reusable presets (`mandatory`, `type2_diabetes`, `metformin_patients`, `hba1c_gt_6_5`, `adult_metformin_hba1c_before`) executed through the exact same generic engine.
   - `independent_verify.py` — Fully isolated streaming raw-CSV verifier (does not import `cohort.py`, `query_builder.py`, `normalization.py`, or `validation.py`).
2. **CLI (`scripts/run_research.py`):** Supports `--list-presets`, `--preset`, `--query-json`, `--explain-plan`, `--verify-independent`, and `--output-json`.
3. **Tests:** Added `tests/test_research.py`, `tests/test_query_builder.py`, and `tests/test_privacy_guard.py`. All **32/32 tests pass** (`0.833 s`).
4. **Full execution & verification against `data/processed/cohortiq.db`:**
   - Mandatory research question: **`66`** distinct patients (`81.08 ms` with `--explain-plan` run; `143.56 ms` inside verification run).
   - Independent raw-CSV verifier: **`66`** distinct patients (`7,642.86 ms`), **`eligible_sets_agree = true`** (`only_in_primary_count = 0`, `only_in_independent_count = 0`).
   - Saved aggregate verification report: `reports/research_verification.json`.
   - Additional presets: `type2_diabetes = 382` (`8.45 ms`), `metformin_patients = 215` (`13.41 ms`), `hba1c_gt_6_5 = 84` (`236.38 ms`), `adult_metformin_hba1c_before = 10` (`15.05 ms`).
   - `EXPLAIN QUERY PLAN` confirmed zero unnecessary full-table scans (`idx_medications_metformin`, `idx_conditions_code`, `sqlite_autoindex_patients_1`, `idx_observations_patient_code_date`, `idx_observations_code`).

### Actual AI Mistakes, Corrections & Rejected Suggestions
1. **Test assertion mistake in `test_before_preset_includes_pre_treatment_patient`:** First run of the 32-test suite had 1 failure because the test erroneously asserted `PT-EXACT-18` (whose HbA1c was *after* `first_med_date`: `2018-04-01 > 2018-03-10`) should appear in the `before` preset. Fixed the test expectation to assert `keys == {PT-BEFORE-ONLY}` and `PT-EXACT-18` not present; all 32 tests passed on re-run.
2. **Rejected unsafe cohort funnel:** Declined to emit intermediate funnel counts (which could expose small suppressed subsets via subtraction across stages) in favor of textual cohort explanations.

### Privacy Limitations & Differencing Risk Documentation
- **Threshold suppression (`k >= 10`) is NOT complete anonymity.** Repeated overlapping queries (e.g., issuing two queries differing by one narrow predicate) can allow **differencing attacks** that infer suppressed counts by subtraction.
- **Recommended future mitigations:** Query-history auditing & rate limiting, complementary suppression across related cells/presets, minimum cohort-overlap (query-set-size) enforcement, and differential privacy / per-researcher privacy budgets.
- **Warehouse-level residual risks:** `patients.birth_date` remains in the restricted local SQLite warehouse (never exposed by the query engine or reports) solely for exact calendar-age calculation; HMAC-SHA256 pseudonymization is not full anonymization.
- **No HTTP API or dashboard yet:** Stopped after Phase 2 awaiting review.

---

## Phase 2.1: Codebase Cleanup and Technical Debt Resolution (2026-12-27)

### Root Cause of the 13 IDE Diagnostics
All 13 diagnostics in `src/cohortiq/profiler.py` originated from the obsolete DuckDB profiling branch after standardizing on Python 3.11 + SQLite:
- 2 missing-module imports (`import duckdb` inside `_create_connection` and `profile_datasets`).
- 11 unresolved `duckdb.DuckDBPyConnection` parameter type annotations on internal DuckDB SQL helpers.

### Cleanup Decisions & Files Modified
- **`src/cohortiq/profiler.py`:** Removed all ~1,000 lines of obsolete DuckDB code, `--engine`/`--memory-limit`/`--threads` CLI flags, and `duckdb` imports/annotations; consolidated cleanly around the working streaming stdlib + SQLite engine (`profiler_stdlib.py`) while keeping `_get_process_memory_mb()`, `UUID_PATTERN`, `profile_datasets()`, `render_markdown_report()`, `save_report()`, and `main()`.
- **`src/cohortiq/profiler_stdlib.py`:** Removed unused `DatasetSpec` import, stale DuckDB docstring/comment wording, and `"duckdb_version": None` metadata field.
- **`src/cohortiq/config.py`:** Updated `DEFAULT_WAREHOUSE_PATH` from `data/warehouse/cohortiq.duckdb` to `data/processed/cohortiq.db` and removed unused `DUCKDB_MEMORY_LIMIT` and `DUCKDB_THREADS`.
- **`src/cohortiq/etl/__init__.py` & `src/cohortiq/warehouse/__init__.py`:** Updated stale package docstrings.
- **`src/cohortiq/etl/ingestion.py`:** Removed unused helper `_pad_or_flag_malformed`.
- **`tests/test_ingestion.py`:** Removed unused `import sqlite3`.
- **`tests/test_profiler.py`:** Removed obsolete `memory_limit`/`threads` kwargs and `"duckdb_version"` fixture field.
- **`pyproject.toml`:** Removed obsolete `[tool.pytest.ini_options]`.
- **`requirements.txt`:** Removed obsolete `# duckdb>=1.1.0` and `# pytest>=8.3.0` lines.
- **`README.md`:** Updated profiler module description and Phase 2.1 architecture note.
- **Preserved intentionally:** Historical DuckDB decisions remain recorded in `AI_LOG.md`, and defensive ignore patterns (`*.duckdb`, `*.duckdb.wal`, `.pytest_cache/`) remain in `.gitignore`.

### Technical Debt Remaining (Low-Risk, Out of Scope for 2.1)
- Minor `if True:` indentation wrapper in `src/cohortiq/profiler_stdlib.py` inside `_run_stdlib_loop` (harmless; left untouched to avoid unnecessary re-indentation churn).
- `src/cohortiq/etl/pipeline.py` still imports private helper `_get_process_memory_mb` from `cohortiq.profiler` (works cleanly; could move to a shared utility module later if desired).
- `data/processed/cohortiq.db` size (`821.77 MB`) and future API/UI phases remain deferred.

---

## Phase 3: Secure Research REST API (2026-12-27)

### Checkpoint Prerequisite
- Committed clean pre-Phase-3 checkpoint: `ceca8842903aba203b8062279d6e90095e00fb61` (`ceca884`).
- Caught and removed an absolute personal filesystem path (`<workspace>/data/raw` -> `data/raw`) in `reports/data_profile.json` and updated `profiler_stdlib.py` to emit `data_dir.name` before committing.

### Work Performed
- Implemented stdlib-only local REST API under `src/cohortiq/api/`:
  - `responses.py` — strict JSON envelopes (`released`, canonical identical `suppressed` without metadata/timing, generic `error`), `allow_nan=False`, and `assert_safe_research_output`.
  - `security.py` — loopback `Host`/`Origin` validation, security headers (`Cache-Control: no-store`, `nosniff`, `no-referrer`, `DENY`, restrictive CSP, no CORS), strict framing (`Transfer-Encoding`/duplicate `Content-Length` rejected), `16 KiB` body limit, strict UTF-8 & JSON parsing (no duplicate keys or `NaN`/`Infinity`), safe static asset resolver blocking traversal/encoding/symlinks/hidden files, and safe structured logging.
  - `report_service.py` — explicit field allowlists over `pipeline_runs`, `etl_summary.json`, and `research_verification.json` (run-linkage check honestly marks the Phase 2 report `historical_or_unverified` because it lacks `warehouse_run_id`).
  - `routes.py` — explicit route allowlist (`/`, `/api/health`, `/api/overview`, `/api/presets`, `/api/research/preset`, `/api/research/query`, `/api/quality`, `/api/privacy`, `/api/verification`), bounded query concurrency (`Semaphore(4)`), zero duplicated SQL logic.
  - `server.py` — `ThreadingHTTPServer` bound to `127.0.0.1` by default, suppressed default raw-URL logging, `server_version="CohortIQ"`, `sys_version=""`, read timeout `5s`.
- Added optional `timeout_seconds` (`set_progress_handler`) to `execute_cohort_query()` in `src/cohortiq/research/cohort.py`.
- Added `scripts/run_server.py`, `tests/test_api.py`, and `tests/test_api_security.py`.
- **Tests:** `42/42` passed (`7.799 s`). Removed unused `import socket` in `tests/test_api.py` caught by AST scan and re-ran `test_api.py`.
- **Full-warehouse smoke test:** All endpoints returned expected responses (`mandatory = 66` in `130.24 ms`, `diagnosis 44054006 = 382` in `12.35 ms`, `health` `6.5 ms`, `presets` `2.54 ms`, `overview` `131.36 ms`, `quality` `143.15 ms`, `privacy` `51.28 ms`, `verification` `46.09 ms`, rejected `patient_id` `400` in `3.05 ms`).

### Errors Caught & Fixed
- Removed unused `import socket` in `tests/test_api.py` and re-ran `test_api.py` (`6/6` passed).
- Restored Phase 2 CLI commands alongside Phase 3 server startup instructions in `README.md`.

### Remaining Security Limitations
- No authentication/authorization (loopback demo only; required for multi-user/production).
- Threshold suppression does not stop repeated-query differencing attacks or unpadded timing side channels.
- `research_verification.json` from Phase 2 lacks `warehouse_run_id`, so `/api/verification` accurately reports `historical_or_unverified` until re-generated with run linkage.
- No HTTPS/TLS termination (local loopback only).
- Does not claim HIPAA, GDPR, or production healthcare compliance.

### Phase 3 Review Corrections (2026-12-27)
1. **Run-ID verification linkage:** Updated `src/cohortiq/research/independent_verify.py` to read the latest completed `pipeline_runs.run_id` and record `warehouse_run_id` in `reports/research_verification.json`. Re-ran verification (`3c6db7523a4c47b595715f012940a02c`, `primary_sql = 66`, `independent_raw_csv = 66`, `eligible_sets_agree = true`). Confirmed `/api/verification` and `/api/overview` now report `current`.
2. **Explanation echo prevention:** Updated `build_cohort_explanation()` in `src/cohortiq/research/query_builder.py` to emit approved clinical labels only and generic descriptions (`"specified diagnosis code"`, etc.) for unrecognized custom inputs.
3. **Explicit static asset manifest:** Replaced extension-only allowlist in `src/cohortiq/api/security.py` with `APPROVED_STATIC_ASSETS` (`index.html`, `app.css`, `app.js`, `favicon.svg`, `favicon.ico`).
4. **Exact same-origin port enforcement:** Updated `validate_host_header()`, `validate_origin_header()`, and `CohortIQRequestHandler._check_host_and_origin()` to enforce exact loopback host and server port match.
5. **Regression tests:** Added tests for missing/mismatched/matching `warehouse_run_id`, unrecognized custom query explanation non-echo, unapproved `.css` asset blocking, wrong-port `Host`, wrong-port `Origin`, cross-host loopback `Origin`, and exact matching same-origin `Origin`. All **43/43 tests pass** (`14.199 s`).

---

## Phase 4: Local Research Dashboard (2026-12-27)

### Work Performed
- Created zero-dependency, CSP-safe frontend inside `src/cohortiq/dashboard/static/` matching the existing approved static asset manifest (`index.html`, `app.css`, `app.js`, `favicon.svg`) — zero external CDNs, zero inline scripts/styles, zero `innerHTML` mutations, and pure SVG bar charts built via `createElementNS`.
- Implemented all six views driven 100% by live API calls (zero hardcoded metrics or answers):
  1. **Overview** — KPI cards, source-to-warehouse reconciliation SVG chart, accepted event-row SVG chart (explicitly labeled rows ≠ patients), quick mandatory query runner, and pipeline runtime/memory/DB size panel.
  2. **Research Lab** — Live preset cards (`GET /api/presets`, `POST /api/research/preset`) and validated custom cohort builder (`POST /api/research/query`) with clear released/suppressed/error states.
  3. **Data Quality** — Table reconciliation summary, medication coverage, unit conversions, quarantined incompatible units, and lab normalization KPIs.
  4. **Privacy & Safety** — Disclosure threshold (`k >= 10`), pseudonymization note, excluded identifiers, restricted local fields, known limitations (differencing & timing side channels, non-compliance disclaimer), and future mitigations.
  5. **Verification** — Run-linkage badge (`current` vs `historical_or_unverified`), threshold-gated Primary SQL vs Independent Raw CSV cards, and agreement banner.
  6. **Documentation** — Mandatory research rules, calendar-aware age & March 1 leap-day policy, architecture stack, and API reference table.
- Minimal backend integration only: defaulted `--static-dir` in `scripts/run_server.py` to `src/cohortiq/dashboard/static` and updated `GET /` in `src/cohortiq/api/server.py` to serve approved `index.html` (with safe fallback to `ROOT_HTML` if absent).
- Added dashboard static-asset & CSP/hygiene assertions to `tests/test_api.py`. All **43/43 tests pass** (`8.134 s`).
- Verified live Windows MIME types (`text/html`, `text/css`, `application/javascript`, `image/svg+xml`) and static hygiene (`STATIC_HYGIENE_OK`).
- Phase 4 changes are **uncommitted** awaiting review.

---

## Phase 4.1: Final UI/UX Refinement and Interactive Safety Lab (2026-12-27)

### Refinements Applied (Static Assets Only — Zero Backend Changes)
- Modified `src/cohortiq/dashboard/static/index.html`, `app.css`, and `app.js` (reusing exact manifest `index.html`, `app.css`, `app.js`, `favicon.svg`; zero new dependencies, zero inline scripts/styles, zero `innerHTML`).
- **Global UI:** Added locally defined inline SVG navigation icons, active left-border indicator, visible `:focus-visible` outlines, `@media (prefers-reduced-motion: reduce)`, `aria-live` status regions, tighter vertical spacing, and readable non-internal terminology.
- **Overview:** Renamed to *Clinical Intelligence Overview* (*"Explore clinical data. Discover cohorts. Preserve privacy."*). Reordered to KPI cards → featured above-the-fold Mandatory Research Question card (`Run Live Query` + `Open in Research Lab`, live API execution, never hardcoded) → reconciliation & event-row SVG charts (distinguishing `Corrected` as an indented subset bar of `Accepted`) → Pipeline Performance & Storage grid. Verification KPI shows `Verified` only when `verification_status === "current"` and `eligible_sets_agree === true`.
- **Research Lab:** Replaced 5-card grid with compact selectable preset list (highlighting `mandatory`), two-column desktop layout (stacked mobile), preset-to-form filter population, contextual disabling of dependent age/timing/unit/threshold filters, stale-result clearing on any edit, duplicate-submission prevention, and `activeQueryToken` stale-response guard.
- **Data Quality:** Renamed labels to *Missing Unit Markers* and *Redacted Free-Text Observations*, readable table names (`Patients`, `Conditions`, `Medications`, `Observations`), explicit reconciliation equation, eGFR quarantine rationale, and medication row-vs-code coverage explanation.
- **Privacy & Safety:** Added interactive 4-test **Privacy Defense Simulator** above policy documentation hitting the live REST API (`A. Individual Patient Targeting`, `B. SQL Injection Test String`, `C. Invalid Comparison Operator`, `D. Small-Cohort Suppression` using synthetic non-existent code `SYNTHETIC_SUPPRESS_DEMO`). Outcomes are validated dynamically from actual HTTP status codes and payloads (canonical exact-3-key check on suppression). Added readable excluded-identifier labels and timing side-channel caveat.
- **Verification & Documentation:** Added accessible native SVG dual-path verification diagram (explaining exact patient-set equality vs counts alone and mandatory-query scope), native SVG end-to-end architecture diagram, and actual verified reproducibility commands.

### Verification Results
- **Live API outcomes (full warehouse):**
  - `A` Patient targeting → `HTTP 400 INVALID_QUERY`, no echo (Passed).
  - `B` SQL injection → `HTTP 400 INVALID_QUERY`, no echo (Passed).
  - `C` Invalid operator (`LIKE`) → `HTTP 400 INVALID_QUERY`, no echo (Passed).
  - `D` Small-cohort suppression (`SYNTHETIC_SUPPRESS_DEMO`) → `HTTP 200`, exact 3-key canonical suppressed payload (`status="suppressed"`, `count=null`, generic message) (Passed).
  - `mandatory` preset → `HTTP 200`, `count = 66`; `type2_diabetes` → `382`; custom lab-only `4548-4 > 6.5%` → `84`; `/api/verification` → `current`, `66` vs `66`, `eligible_sets_agree = true`.
- **Static hygiene:** `STATIC_HYGIENE_OK` (no personal paths, no hardcoded dataset counts, no `innerHTML`, no inline styles/scripts/events, no external URLs).
- **Regression tests:** `43/43` passed (`7.181 s`); `compileall -q src scripts tests` exited `0`.
- **Browser automation limitation:** Automated Chrome inspection/screenshots could not run because Chrome remote debugging is disabled (`DevToolsActivePort` missing). Manual verification checklist provided in Phase 4.1 summary.
- **Uncommitted:** Changes are in working tree only awaiting human review before final commit.

---

## Phase 4.2: Final UI Corrections, Security Audit and Feature Freeze (2026-12-27)

### Targeted UI & Terminology Corrections (Static Assets Only)
- **Sticky desktop sidebar & Research Lab result panel (`app.css`):** Replaced `overflow-x: hidden` with `overflow-x: clip` on `html, body` (which otherwise breaks `position: sticky` in Chromium), added `max-height: 100vh; overflow-y: auto` on `.sidebar` for short desktop viewports, and added `max-height: calc(100vh - 40px); overflow-y: auto` on `.sticky-result` (disabled cleanly on mobile/narrow viewports `<= 1120px` and `<= 900px`).
- **Unambiguous preset selection (`app.css`, `app.js`):** Added visible `Selected` pill badge and stronger teal ring on `.preset-item.is-selected` alongside `aria-selected`.
- **Privacy wording (`index.html`, `app.js`):** Replaced `"no timing or metadata"` with `"suppressed response bodies omit execution timing metadata"`, preserving the HTTP timing side-channel caveat and non-compliance disclaimer.
- **Data Quality wording (`index.html`, `app.js`):** Renamed *Missing Unit Markers* to *Literal Null Unit Markers* with clarifying sub-label (`"Literal 'null' unit sentinels normalized to SQL NULL (not all blank/missing units)"`), and refined the medication row-vs-code coverage footnote to accurately describe the 26 unmapped codes (brand-only contraceptive packs, vitamin/supplement formulations, and multi-ingredient combinations).
- **Clinical wording (`index.html`):** Renamed featured card heading from *"Post-Initiation HbA1c Elevation..."* to *"Post-Initiation HbA1c > 5.7% in Adult T2D Metformin Patients"* so it implies neither causality nor baseline increase.

### Final Audit & Status
- **Live API outcomes verified:** `mandatory = 66`, `type2_diabetes = 382`, `metformin_patients = 215`, `hba1c_gt_6_5 = 84`, `verification = current` (`66` vs `66`, `eligible_sets_agree = true`), all 4 Privacy Defense Simulator checks passed with expected HTTP statuses and safe contracts.
- **Repository security & history audit:** `54` tracked files, `0` excluded/sensitive files tracked, `0` personal paths / HMAC keys / pseudonyms / private keys in Git history, `0` flags in working-tree candidate files; fixed trailing blank line at EOF in `AI_LOG.md` reported by `git diff --check`.
- **Browser QA status:** Automated Chrome inspection remains blocked (`DevToolsActivePort` missing). Manual checklist supplied; no browser results fabricated.
- **Feature freeze:** Uncommitted and not pushed; awaiting final approval.

---

## Phase 5.1: Pipeline Resilience Lab & Reusability Validation (2026-12-28)

### Baseline & Implementation
- Built on clean baseline commit `538ab35` (tag `v1.0.0-hackathon-baseline`).
- Created `src/cohortiq/resilience/fixtures.py` (deterministic synthetic 4-CSV generators with zero real rows copied) and `src/cohortiq/resilience/runner.py` (isolated `tempfile.TemporaryDirectory` runner with ephemeral SQLite DB + ephemeral HMAC key, asserting actual DB contents and `audit_events` + strict allowlisted outputs).
- Integrated `GET /api/resilience/scenarios` and `POST /api/resilience/run` into `src/cohortiq/api/routes.py` and `src/cohortiq/api/server.py` (bounded by `resilience_semaphore = Semaphore(1)`, strict payload validation, zero input echo).
- Added **Resilience Lab** as the 7th sidebar view (immediately after *Data Quality*) inside existing static assets (`index.html`, `app.css`, `app.js` — zero new asset files, strict CSP compliant, no `innerHTML`).
- Added `tests/test_resilience.py` covering all 8 scenarios, temp-dir cleanup on success and injected failure, alternative-dataset validation, API security, unknown-scenario rejection, and `503 SERVER_BUSY` concurrency protection.

### Actual Observed Scenario Outcomes (Isolated Temp Warehouses)
1. **A (`invalid_calendar_date`):** Passed — `src=2, acc=1, rej=1`, `START_INVALID_CALENDAR_DATE` (`115.85 ms`).
2. **B (`unknown_patient_reference`):** Passed — `src=2, acc=1, rej=1`, `UNKNOWN_PATIENT_REFERENCE`, 0 FK violations (`84.0 ms`).
3. **C (`exact_duplicate_observation`):** Passed — `src=3, acc=2, dup=1`, `EXACT_DUPLICATE_ROW` (`83.79 ms`).
4. **D (`incompatible_lab_unit`):** Passed — `src=2, acc=1, rej=1`, `INCOMPATIBLE_UNIT_EGFR_ML_MIN` (`90.35 ms`).
5. **E (`invalid_medication_interval`):** Passed — `src=2, acc=2, corr=1`, `STOP_BEFORE_START`, valid `START` preserved, `STOP -> NULL` (`105.72 ms`).
6. **F (`literal_null_unit`):** Passed — `src=2, acc=2, corr=1`, `UNIT_SENTINEL_NULL`, plus `NON_ALLOWLISTED_TEXT_VALUE` on `69453-9` (`149.43 ms`).
7. **G (`unknown_medication_code`):** Passed — `src=2, acc=2`, `mapping_status='unmapped'`, `generic_name=NULL`, `is_metformin=0`. **Accurate ETL note:** tracked in `medication_normalization.unmapped_codes` summary (`UNMAPPED_MEDICATION_SUMMARY`); current ETL does not emit a row-level `audit_events` row for unmapped meds (policy documented accurately, ETL semantics unchanged).
8. **H (`non_allowlisted_free_text`):** Passed — `src=2, acc=2, corr=1`, `NON_ALLOWLISTED_TEXT_VALUE` + `UNIT_SENTINEL_NULL`, synthetic marker absent from DB, audit table, and API response (`285.46 ms`).

### Alternative-Dataset Reusability & Preservation Checks
- **Alternative 15-patient synthetic dataset:** `11/11` checks passed (all 4 CSVs reconciled, 0 FK violations, invalid date rejected, eGFR quarantined, dup removed, unmapped med accepted, independent expected `mandatory = 10` released, no double counting, `0/1/9` identical suppressed, stable pseudonyms & identical totals across repeated runs).
- **Regression tests:** `47/47` passed (`12.319 s`); `compileall` exited `0`; `STATIC_HYGIENE_OK`.
- **Main warehouse byte-for-byte preservation:** `run_id = 3c6db7523a4c47b595715f012940a02c`, DB SHA-256 `bb6ac84ccd22c1cc652cfbeb10a480b2fa304c7d11c8be2a642e058314f271b0`, HMAC key SHA-256 `c3d286de293773de4846e584aca367cf21eba981a253d1dce76ade9a6fd0c239` — all matched identically before and after.
- **Browser QA limitation:** Automated Chrome inspection remains blocked (`DevToolsActivePort` missing). Restarted local server so new `/api/resilience/*` routes are live at `http://127.0.0.1:8000`.
- **Uncommitted:** Awaiting human review before committing Phase 5.1.

---

## Phase 5.2: Intelligent Research Studio (2026-12-28)

### Phase 5.1 Checkpoint & Reusability Boundary Tightening
- Added explicit individual synthetic boundary assertions to `run_alternative_dataset_validation()` in `src/cohortiq/resilience/runner.py` and `tests/test_resilience.py` (`exact_eligible_set_matches_expected`, `age_exact_18_included`, `age_under_18_first_med_excluded`, `hba1c_exact_5_7_excluded`, `same_day_hba1c_excluded`, `multi_obs_and_dup_counted_once`, `missing_diagnosis_excluded`, `missing_medication_excluded`) using ephemeral pseudonym comparison without exposing any IDs/keys.
- Verified `47/47` tests, `compileall`, `git diff --check`, `SECURITY_HITS: []`, mandatory = `66`, and current verification linkage, then committed Phase 5.1 cleanly on `main` at **`d8680bbb09bc014a264325d4179aec7a9bfc5b48`** (`d8680bb`) with message `feat: add isolated pipeline resilience lab and dataset reusability validation` (not pushed).

### Implementation Summary (Deterministic Rule-Based — NOT Generative AI)
- Created `src/cohortiq/research/interpreter.py` — a local, zero-dependency, deterministic rule-based interpreter translating a conservative allowlisted grammar into validated `CohortQuerySpec` dicts with four explicit outcomes (`ready`, `needs_clarification`, `unsupported`, `invalid`), zero DB access, zero auto-execution, and zero raw question echo.
- Added `POST /api/research/interpret` in `src/cohortiq/api/routes.py` enforcing strict envelope (`{"question": str}`), allowlisted response fields, `assert_safe_research_output()`, Host/Origin/CSP/`no-store` protections, and safe logging.
- Added **Research Studio** sidebar navigation entry immediately after *Research Lab* across existing approved static assets (`index.html`, `app.css`, `app.js` — zero new static files, zero `innerHTML`, zero inline scripts/styles, zero external URLs). Features: composer with char counter (`0 / 500`), deterministic-not-LLM scope & no-PII notices, 4 clickable suggested examples (populate only), criteria cards + expandable JSON preview (no raw SQL), explicit confirmation buttons (`Run Validated Query`, `Open in Research Lab`, `Edit Question`), stale-response token guards, invalidation on edit, reused `renderResearchResult()` suppression rendering, and structured clarification/unsupported/invalid banners.
- Added `tests/test_interpreter.py` testing all interpreter rules completely isolated from SQLite plus live loopback HTTP integration tests.

### Mistakes Caught & Fixed During Development
- **Span-masking whitespace mismatch in temporal regexes:** Caught during design review that masking `metformin` before matching `TEMPORAL_AFTER_RE` / `TEMPORAL_BEFORE_RE` leaves multi-space gaps (`after their first           date`). Fixed regexes to match cleanly after medication masking.
- **Disjunction check ordering (`test_interpreter.py` caught 2 failures):** `DISJUNCTION_RE` initially ran before `LAB_CLAUSE_RE`, causing `"greater than or equal to"` to trigger `UNSUPPORTED_DISJUNCTION`, and multi-diagnosis check ran before `DISJUNCTION_RE`, causing `"type 2 diabetes or prediabetes"` to report `MULTIPLE_DIAGNOSES`. Reordered checks so `LAB_CLAUSE_RE` executes before `DISJUNCTION_RE`, and `DISJUNCTION_RE` executes before `MULTIPLE_DIAGNOSES`/`MULTIPLE_MEDICATIONS`. Both failures resolved cleanly.
- **Transient Windows `test_concurrent_requests_safe` timeout:** Seen once while `task-636` ran; passed on solo re-run (`54/54 OK`, `11.140 s`).

### Browser QA Status & Uncommitted State
- **Browser QA blocker:** Automated Chrome inspection remains unavailable because Chrome remote debugging is disabled (`DevToolsActivePort` missing). No browser results or screenshots fabricated.
- **Server restarted:** Daemon server restarted on `http://127.0.0.1:8000` with Phase 5.2 `/api/research/interpret` and updated dashboard assets live.
- **Uncommitted:** Phase 5.2 changes remain uncommitted in the working tree awaiting human review before committing or pushing.

---

## Phase 5.3: Research Methodology Advisor (2026-12-28)

### Phase 5.2 Checkpoint
- Diagnosed hung `task-655` (PowerShell scriptblock stdin piping did not forward here-string to `python.exe -`), cancelled it, and reran verification cleanly via scratch script (`task-685`).
- Confirmed `54/54` tests passing (`14.799 s`), `compileall` exit `0`, `git diff --check` exit `0`, zero security/PII leaks, mandatory = `66`, verification = `current` (`agree = True`), resilience `8/8`, privacy simulator `4/4`.
- Committed Phase 5.2 cleanly on `main` at **`64bec8911b342244b7ecc553378515dd805ff5fc`** (`64bec89`) with message `feat: add deterministic clinical research studio` (not pushed).

### Implementation Summary (Deterministic Rule-Based — NOT Generative AI / Clinical Advice)
- Created `src/cohortiq/research/methodology.py` producing structured, auditable, criteria-only guidance with stable `rule_id`s across 10 sections (summary, design, population, clinical criteria, temporal definition, counting methodology, interpretation guidance, limitations, non-executable future research, privacy considerations). Explicitly rejects free-text `name`/`description`, unknown keys, raw questions, SQL, counts, and patient-targeting filters; never echoes unrecognized custom codes; zero DB/CSV/count access.
- Added `POST /api/research/methodology` in `src/cohortiq/api/routes.py` preserving all existing security headers, Host/Origin checks, body caps, strict JSON parsing, `no-store`, and safe logging.
- Integrated collapsed-by-default **Research Methodology Advisor** panels into both **Research Studio** and **Research Lab** (inside `.lab-left` to avoid overlapping the sticky Research Result card on desktop; no new sidebar tab) using existing approved static assets (`index.html`, `app.css`, `app.js`). Enforced stale-guidance clearing on criteria changes and async stale-token protection.
- Added `tests/test_methodology.py` (6 new unit + HTTP integration tests covering mandatory, diagnosis-only, med-only, lab-only, age ranges, before/after/any timing, non-executable future research, determinism, no-echo validation, zero DB access, cohort-size independence, and preserved `k >= 10` suppression).

### Verification & Status
- **Full regression suite (solo):** `60/60` passed (`15.112 s`), `compileall` exit `0`, `git diff --check` exit `0`, zero `innerHTML`/inline styles/scripts/external URLs/personal paths.
- **Live API outcomes:** Mandatory = `66`, verification = `current` (`66` vs `66`, `eligible_sets_agree = True`), resilience `8/8`, privacy simulator `4/4`, Research Studio check = `ready`, methodology `200` for mandatory (`35` rules), diagnosis-only (`16` rules), medication-only (`18` rules), lab-only (`20` rules).
- **Main warehouse & HMAC key:** Byte-for-byte unchanged (`run_id = 3c6db7523a4c47b595715f012940a02c`).
- **Browser QA blocker:** Automated Chrome inspection remains unavailable (`DevToolsActivePort` missing). Local server restarted at `http://127.0.0.1:8000` for manual review.
- **Uncommitted:** Phase 5.3 remains uncommitted awaiting explicit approval. Do not commit or push yet.

---

## Phase 5.4: Reproducible Research Reports (2026-12-28)

### Phase 5.3 Checkpoint
- Ran solo test suite (transient Windows `TCPServer.request_queue_size = 5` timeout on `test_concurrent_requests_safe` passed immediately on solo rerun `0.660 s`; `60/60` verified), `compileall` exit `0`, `git diff --check` exit `0`, zero security/PII leaks, mandatory = `66`, verification = `current` (`agree = True`), resilience `8/8`, privacy simulator `4/4`.
- Committed Phase 5.3 cleanly on `main` at **`24b128334c53e95cdca9774fb0796f2f4c46b823`** (`24b1283`) with message `feat: add deterministic research methodology advisor` (not pushed).

### Implementation Summary
- Created `src/cohortiq/research/reporting.py` reusing `CohortQuerySpec`, `execute_cohort_query`, `generate_methodology_guidance`, `get_preset("mandatory")`, `_get_latest_pipeline_run`, `_summarize_verification`, `suppressed_research_response`, and `assert_safe_research_output`. Computes deterministic canonical SHA-256 query fingerprint (`qfp_<sha256>`), enforces exact canonical mandatory verification matching (`verified_current` vs `historical_or_unverified` vs `custom_query / not_available`), masks unrecognized custom codes in `reproducibility.canonical_query`, and returns the exact canonical 3-key suppressed response for `count < 10` (no report/fingerprint/timestamp/metadata).
- Added `POST /api/research/report` in `src/cohortiq/api/routes.py` (passing `reports_dir` from `src/cohortiq/api/server.py`) with strict validation rejecting `name`/`description`/`count`/`question`/unknown/PII keys, `query_semaphore` concurrency control, `Cache-Control: no-store`, Host/Origin checks, zero server-side persistence, and no-echo logging.
- Integrated **Generate Research Report** buttons, dedicated **Report Preview** panel, and three client-side exports (**Print / Save as PDF** A4 `@media print`, **Download JSON**, **Download Markdown** with control-char escaping and object URL revocation) into both **Research Lab** and **Research Studio** inside existing approved static assets (`index.html`, `app.css`, `app.js`). Enforced stale-report clearing on edit/view-switch/re-run, stale-token guards, and disabled state for suppressed/stale/unexecuted results.
- Added `tests/test_reporting.py` (4 comprehensive unit, synthetic API, suppression, verification-scope, fingerprinting, immutability, and live smoke tests).

### Verification & Status
- **Full regression suite (solo):** `64/64` passed (`17.428 s`), `compileall` exit `0`, `git diff --check` exit `0`, zero `innerHTML`/inline styles/scripts/external URLs/personal paths.
- **Live API outcomes:** Mandatory = `66`, verification = `current` (`agree = True`), resilience `8/8`, privacy simulator `4/4`, Research Studio examples `382 / 215 / 84 / 66`, methodology check `200 ok (16 rules)`.
- **Live reports:** Mandatory (`qfp_fd44094242288d4af04b1ecc7d0f987224dbae5d5b72ebc73019952b66014a5e`) → `200 released 66 verified_current`; Custom T2D (`qfp_35f7c191d0feb7c62ff10fc3430cf75a72e76a654b8cee7b646c01174f71e6b9`) → `200 released 382 custom_query / not_available`; Suppressed (`SYNTHETIC_SUPPRESS_DEMO`) → `200` exact 3-key canonical suppressed payload.
- **Main warehouse & HMAC key:** Byte-for-byte unchanged (`run_id = 3c6db7523a4c47b595715f012940a02c`).
- **Browser QA blocker:** Automated Chrome inspection remains unavailable (`DevToolsActivePort` missing). Local server restarted at `http://127.0.0.1:8000` for manual review.
- **Uncommitted:** Phase 5.4 changes remain uncommitted awaiting explicit approval. Do not commit or push yet.

---

## Final UI Refinement, Pre-Submission Audit & Stabilization (Phase 5.5 – Phase 7.2, 2026-12-28)

### Checkpoint & Branch History
- Committed Phase 5.4 (`feat: add reproducible privacy-safe clinical research reports`) cleanly on `main` at **`8e84886`**.
- Created feature branch **`feature/clinical-intelligence-ui-v2`** from `8e84886` for presentation-layer refinement (backend logic, schema, ETL, privacy guard, and API contracts preserved).

### Visual Identity Iterations
1. **Clinical Intelligence 2.0 (intermediate):** Upgraded layout, bento grid, collapsible desktop sidebar, and light/dark CSS token architecture while keeping all existing DOM IDs and API bindings.
2. **Morning Mist × Lavender Cloud (rejected):** Soft mint/eucalyptus/lavender palette evaluated visually and **rejected by the product owner**.
3. **Crimson Precision × Crimson Noir (approved):** Replaced the rejected palette with an editorial red/white light theme (**Crimson Precision**) and charcoal/crimson dark theme (**Crimson Noir**) strictly inside the existing four approved static assets (`app.css`, `app.js`, `favicon.svg`, `index.html`). Legacy palette audit returned `LEGACY_AUDIT_CLEAN` (zero leftover mint, eucalyptus, teal, lavender, or navy styling tokens). Product owner approved this final visual identity.

### Phase 7.1 Pre-Submission Audit Highlights
- **Git & secret protection:** Full `git log --all -p` and index scan found `0` raw CSVs, `0` SQLite databases, `0` HMAC secret keys, `0` personal absolute paths, `0` private key headers, and `0` real pseudonym tokens. Synthetic UUID/SSN matches exist only inside `tests/` fixtures.
- **Static hygiene:** `104/104` preserved DOM IDs, `node --check app.js` exited `0`, `git diff --check` exited `0`, zero `innerHTML`, zero inline scripts/styles/event handlers, zero external URLs or CDNs.
- **Live functionality:** All 11 GET routes returned `200` with CSP + `Cache-Control: no-store`; mandatory query = `66`, `type2_diabetes = 382`, `metformin_patients = 215`, `hba1c_gt_6_5 = 84`, verification = `current` (`eligible_sets_agree = true`), Resilience Lab = `8/8 passed`, Privacy Defense Simulator = `4/4 passed`, Studio = `ready`, Methodology = `200 ok (35 rules)`, Report mandatory = `released 66 verified_current`, Report suppressed = exact 3-key payload.
- **Intermittent issue flagged:** Full test suite returned `63/64` once due to an intermittent loopback TCP `TimeoutError` in `test_api.TestAPI.test_concurrent_requests_safe` (also observed once during parallel execution in Phase 5.2/5.3).

### Phase 7.2 Stabilization, Documentation & Final Verification
- **Concurrency investigation & minimal fix:**
  - Confirmed `socketserver.TCPServer.request_queue_size = 5` and `http.server.ThreadingHTTPServer.request_queue_size = 5`, while `test_concurrent_requests_safe` fires 12 simultaneous loopback requests across `ThreadPoolExecutor(max_workers=8)`.
  - Pre-fix isolated reproduction (10 runs): `10/10` passed (confirming intermittency under load/backlog pressure rather than a deterministic logic bug).
  - Applied the smallest safe server change in `src/cohortiq/api/server.py`: set `request_queue_size = 64` on `CohortIQHTTPServer` with a concise explanatory comment. No semaphores, timeouts, body limits, headers, CSP, validation, or privacy rules were modified.
  - Post-fix verification: `test_concurrent_requests_safe` passed **`10/10` consecutive isolated runs** (`~0.62–0.66 s` each). Two consecutive full `unittest` suite runs passed **`64/64` (`13.305 s`, exit `0`)** and **`64/64` (`12.868 s`, exit `0`)**.
- **Final documentation & cleanup:**
  - Rewrote `README.md` with verified aggregate metrics from `reports/etl_summary.json` and `reports/research_verification.json`, Mermaid architecture diagram (showing separate independent-verification and isolated resilience paths), exact CLI commands verified against `argparse`, complete 14-route reference, data quality reconciliation, privacy limitations, reproducibility instructions, future scope, and author/AI transparency credit (**Sohan Kambale**).
  - Cleaned obsolete deferred-package comments in `requirements.txt` to document zero third-party runtime dependencies.
  - Restarted the local loopback server (`http://127.0.0.1:8000`) with the stabilized `server.py`.
- **Preservation & honesty notes:**
  - No frontend files (`app.css`, `app.js`, `favicon.svg`, `index.html`) were modified during Phase 7.2.
  - Main warehouse (`data/processed/cohortiq.db`) and HMAC key were preserved byte-for-byte (never rebuilt or exposed).
  - Automated Chrome browser QA remains unavailable in this environment (`DevToolsActivePort` missing); no automated screenshots or browser test metrics were fabricated. Manual visual review was performed locally by the product owner.
  - A fresh clean-clone end-to-end execution was not separately run during feature freeze.
  - All Phase 7.2 and approved frontend changes remain **uncommitted and unpushed** awaiting explicit product-owner approval.

---

## Phase 7.2B: Temporal Privacy Verification & Official Bonus Completion (2026-12-28)

### Scope & Implementation
- Implemented the official optional **date-shifting bonus** as an isolated, standard-library module without modifying existing ETL semantics, query engine logic, privacy guards, API contracts, or the approved Crimson Precision × Crimson Noir frontend:
  - `src/cohortiq/privacy/__init__.py`
  - `src/cohortiq/privacy/temporal_shift.py` (`temporal-shift-hmac-sha256-v1`, domain-separated HMAC-SHA256 subkey `cohortiq:v1:temporal_shift:subkey`, deterministic nonzero offsets in `±365` days, literal calendar-date preservation for date-only & timestamp fields, exact `age ≥ 18` eligibility preservation using March 1 leap-day rule, explicit `NoValidOffsetError` failure, disk-space check, `tempfile.TemporaryDirectory` isolation with guaranteed cleanup, and `k >= 10` suppression).
  - `scripts/verify_temporal_privacy.py` (configurable CLI following existing project conventions).
  - `tests/test_temporal_shift.py` (7 comprehensive unit and end-to-end tests covering all 22 required behaviors).
  - `reports/temporal_privacy_verification.json` (privacy-safe aggregate verification report; zero patient IDs, pseudonyms, offsets, birth dates, or personal paths).
- **Dashboard integration decision:** Kept the approved Crimson Precision × Crimson Noir frontend untouched to avoid unnecessary UI/API risk during feature freeze; CLI + verified aggregate JSON report satisfy the official bonus cleanly.

### Verified Full-Dataset Run (`167.4 s`)
- Executed `scripts/verify_temporal_privacy.py --raw-dir data\raw --orig-db-path data\processed\cohortiq.db --output-json reports\temporal_privacy_verification.json` (free disk space at start: `34.43 GiB`).
- **Date-field inventory (verified from actual CSV headers):** `patients.csv` (`BIRTHDATE`, `DEATHDATE`), `conditions.csv` (`START`, `STOP`), `medications.csv` (`START`, `STOP`), `observations.csv` (`DATE`).
- **Transformation:** `3,539 / 3,539` patients assigned valid nonzero offsets (`0` zero offsets); `2,265,829` valid dates shifted; `35,826` blank dates preserved; `0` invalid dates; `100%` offset consistency across all 4 files.
- **Invariant preservation:** `215 / 215` metformin patients preserved exact `age ≥ 18` eligibility (`0` violations); `0` violations across `215` earliest-metformin checks, `9,618` HbA1c-vs-metformin temporal pairs, and `373,258` `START`/`STOP` pairs.
- **Mandatory query & independent verification:** `original = 66` (released), `shifted = 66` (released), `shifted_independent_raw_csv = 66` (released), `original_vs_shifted_sets_agree = true`, `shifted_sql_vs_independent_raw_agree = true`, `shifted_etl_reconciled = true`.
- **Preservation & cleanup:** `original_warehouse_preserved = true`, `temp_artifacts_cleaned = true` (ordinary filesystem deletion, not forensic erasure).

### Cleanup, Documentation & Decisions
- Removed unused imports (`sqlite3`, `Pseudonymizer`) and unused constant `MIN_FREE_DISK_BYTES_DEFAULT` from `temporal_shift.py`, plus unused imports and unclosed-file `ResourceWarning`s in `tests/test_temporal_shift.py`.
- Updated `README.md` with both hackathon bonuses (**Temporal Privacy Verification** + original-feature inspiration behind Research Studio/Methodology Advisor/Reports), exact CLI instructions, repository tree, and explicitly labeled *proposed future* repeated-query differencing mitigations.
- Remaining changes stay **uncommitted and unpushed** awaiting product-owner approval.

