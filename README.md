# CohortIQ

Privacy-first clinical data engineering and research platform built on **Python 3.11 and SQLite** (zero third-party runtime dependencies required for Phase 0 and Phase 1).

CohortIQ transforms four raw synthetic clinical CSV datasets (`patients.csv`, `conditions.csv`, `medications.csv`, `observations.csv`) into a standardized, privacy-protected, reconciled, and queryable SQLite clinical data warehouse.

## Architecture Decision

Following repeated PyPI download timeouts (`8.3 kB/s`) during Phase 0, CohortIQ standardized on **Python 3.11 + stdlib `sqlite3`** (`csv`, `sqlite3`, `datetime`, `decimal`, `hashlib`, `hmac`, `secrets`, `pathlib`, `argparse`, `json`, `unittest`) as the sole runtime and testing stack. Obsolete DuckDB profiler code was removed in Phase 2.1 (historical decision preserved in `AI_LOG.md`).

## Project Status

- **Phase 0 (Complete):** Modular scaffold, privacy-safe aggregate profiler, and profiling reports (`reports/data_profile.*`).
- **Phase 1 (Complete):** Streaming ETL, terminology & unit normalization, exact row deduplication, HMAC-SHA256 pseudonymization, SQLite warehouse with enforced foreign keys and indexes, full audit/reconciliation, and `unittest` suite.
- **Phase 2 (Complete):** Parameterized clinical research query engine, exact calendar-aware age calculation, centralized `k >= 10` privacy guard, five presets, independent raw-CSV verifier (100% set agreement), and 32 passing unit tests.
- **Phase 3 (Complete):** Local loopback-only secure REST API using stdlib `ThreadingHTTPServer`, allowlisted routes, exact same-origin port enforcement, explicit static asset manifest, run-linked independent verification (`current`), non-echoing query explanations, and 43 passing unit + integration tests.
- **Phase 4 / 4.1 / 4.2 (Baseline tag `v1.0.0-hackathon-baseline`):** Zero-dependency, CSP-safe Clinical Intelligence dashboard (`index.html`, `app.css`, `app.js`, `favicon.svg`) with sticky desktop sidebar & Research Lab result panel, interactive 4-test Privacy Defense Simulator, dual-path SVG Verification diagram, and end-to-end Architecture diagram.
- **Phase 5.1 (Complete — awaiting review):** Isolated Pipeline Resilience Lab (`src/cohortiq/resilience/`, `GET /api/resilience/scenarios`, `POST /api/resilience/run`, and **Resilience Lab** dashboard tab) validating 8 deliberately malformed synthetic failure scenarios + 11 alternative-dataset reusability checks inside ephemeral temp directories without touching the main warehouse. **47/47 unit & integration tests passing.**
- **Browser QA status:** Automated Chrome checks remain blocked by disabled Chrome remote debugging (`DevToolsActivePort` missing).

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

# Phase 3 Local REST API (loopback only, stdlib only)
.\.venv\Scripts\python.exe scripts\run_server.py --db-path data\processed\cohortiq.db --host 127.0.0.1 --port 8000
```

## Phase 3 Local Research REST API

Local loopback-only (`127.0.0.1`) demonstration server built exclusively on Python 3.11 stdlib (`http.server.ThreadingHTTPServer`). Not intended for public exposure or multi-user production deployment without authentication, RBAC, TLS, and differencing defenses.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Minimal HTML readiness page |
| `GET` | `/api/health` | Warehouse readiness & schema compatibility (`503` if unavailable) |
| `GET` | `/api/overview` | Reconciliation record counts vs threshold-gated patient count |
| `GET` | `/api/presets` | Preset IDs, titles, descriptions, and query definitions (no cached counts) |
| `POST` | `/api/research/preset` | Execute a named preset (`{"preset":"mandatory"}`) |
| `POST` | `/api/research/query` | Execute a validated custom JSON cohort query |
| `POST` | `/api/research/interpret` | Deterministically translate a supported clinical question into a validated query spec (zero DB access or auto-execution) |
| `POST` | `/api/research/methodology` | Generate deterministic research methodology guidance from validated query criteria only (zero DB access or counts) |
| `POST` | `/api/research/report` | Execute a validated query through the privacy guard and return a reproducible report (or canonical 3-key suppression for `k < 10`) |
| `GET` | `/api/quality` | Allowlisted ETL reconciliation, normalization, and quarantine summaries |
| `GET` | `/api/privacy` | Threshold, pseudonymization, differencing risk, and limitations |
| `GET` | `/api/verification` | Independent verification summary (run-linkage check & suppression) |
| `GET` | `/api/resilience/scenarios` | Allowlisted synthetic ETL failure scenario definitions (no execution results) |
| `POST` | `/api/resilience/run` | Execute one allowlisted scenario (`{"scenario":"..."}`) or `{"run_all":true}` in an isolated temp warehouse |

Example requests:

```powershell
# Released preset response
# {"status":"released","count":66,"explanation":"Distinct patients matching: ..."}
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/research/preset -ContentType 'application/json' -Body '{"preset":"mandatory"}'

# Custom cohort query
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/research/query -ContentType 'application/json' -Body '{"diagnosis_code":"44054006"}'
```

- **Suppressed response (`0..9`):** `{"status":"suppressed","count":null,"message":"Result withheld because it does not meet the minimum cohort size."}` (identical across all counts `< 10`; no timing or metadata).
- **Security controls:** Loopback-only binding, exact same-origin `Host` & `Origin` enforcement (including server port), no permissive CORS, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, restrictive `CSP`, 16 KiB max body, strict UTF-8 & JSON parsing (no duplicate keys, no `NaN`/`Infinity`), rejection of `Transfer-Encoding` and duplicate `Content-Length`, bounded query concurrency (`Semaphore(4)`), SQLite `set_progress_handler` timeout (`5s`), read-only DB connections per request, safe structured logging (no raw URLs/inputs), approved-label-only query explanations (never echoing unrecognized custom strings), and explicit static asset manifest (`/static/*` only, never repo root).
- **Verification linkage:** `reports/research_verification.json` records `warehouse_run_id`; `/api/verification` returns `report_status: "current"` only when it matches the latest completed `pipeline_runs.run_id` (otherwise `"historical_or_unverified"`).
- **Troubleshooting:** If `/api/health` returns `503`, confirm `data/processed/cohortiq.db` exists and matches schema version `1.0.0`. If startup fails with port in use, pass `--port 8001`.
- **Compliance & limitations:** Threshold suppression does not prevent repeated-query differencing or timing side channels. This project does **not** claim HIPAA, GDPR, or production healthcare compliance.

## Phase 2 Clinical Research Semantics & Privacy

- **Mandatory research question:** Distinct patients aged ≥ 18 on their earliest valid metformin `START` calendar date, with type 2 diabetes (`44054006`, any date), and at least one HbA1c (`4548-4`, `%`) strictly `> 5.7` on a calendar date strictly after their first metformin date.
- **Calendar-aware age calculation:** `year(event) - year(birth) - (1 if MM-DD(event) < MM-DD(birth) else 0)` (no `/365` or `/365.25` approximation). **Leap-day policy (March 1 rule):** patients born on Feb 29 advance to the next integer age on March 1 in non-leap years and Feb 29 in leap years.
- **Independent verification:** `src/cohortiq/research/independent_verify.py` streams all four raw CSVs independently (without importing `cohort.py`, `query_builder.py`, `normalization.py`, or `validation.py`) and compares eligible sets internally without exposing IDs.
- **Query validation & SQL safety:** Only allowlisted operators (`>`, `>=`, `<`, `<=`, `=`), validated finite thresholds, medication requirement for age/temporal filters, 100% bound `?` parameters, read-only SQLite connection (`mode=ro`), and explicit rejection of individual-targeting/raw-SQL keys.
- **Minimum cohort threshold (`k >= 10`) & differencing risk:** Counts `0..9` return an identical generic suppressed response (`status="suppressed"`, `count=null`). Threshold suppression alone does **not** guarantee anonymity — repeated overlapping queries can enable **differencing attacks** by subtraction. Future mitigations include query-history auditing, complementary suppression, minimum cohort-overlap controls, and differential-privacy budgets.


## Phase 5.2 Intelligent Research Studio (Deterministic, Not Generative AI)

Research Studio (`src/cohortiq/research/interpreter.py`, `POST /api/research/interpret`, sidebar view **Research Studio** immediately after *Research Lab*) provides a **deterministic, rule-based** clinical question interpreter. It does **not** use generative AI, LLMs, external APIs, or network requests.

- **Data flow:** Plain-text question (≤ 500 chars) → `POST /api/research/interpret` (zero DB access, zero automatic execution, no raw input echo or logging) → validated `CohortQuerySpec` preview + criteria cards → explicit user confirmation via **Run Validated Query** (`POST /api/research/query`) or **Open in Research Lab** handoff.
- **Allowlisted terminology:**
  - Diagnoses: `type 2 diabetes` / `type ii diabetes` / `T2D` / `T2DM` → SNOMED `44054006`; `prediabetes` → `15777000`; `diabetic renal disease` → `127013003`; `hyperglycemia` → `80394007`. Bare `"diabetes"` is never assumed to mean type 2 diabetes (`needs_clarification`).
  - Medications: `metformin` → normalized `is_metformin = 1` (including validated combination products), plus existing approved generics (`lisinopril`, `simvastatin`, `amlodipine`, `hydrochlorothiazide`).
  - Observations: `HbA1c` / `A1c` / `glycated hemoglobin` / `hemoglobin A1c` → LOINC `4548-4` requiring explicit `%` / `percent` unit when a numeric threshold is supplied.
  - Age & timing: `adult` / `aged >= 18` / `18 or over` strictly at earliest medication `START` date (March 1 leap-day policy); strictly `after` / `before` relative to earliest medication `START` date.
  - Operators: `>`, `>=`, `<`, `<=`, `=` (and approved word/Unicode equivalents).
- **Explicit outcomes:** `ready` (entire question parsed & validated through `CohortQuerySpec.from_dict()`), `needs_clarification` (ambiguous or incomplete criteria, no partial query), `unsupported` (negation, disjunction, causal claims, non-count aggregations, unsupported diagnoses/labs/units/age semantics/windows, or unrecognized residual clauses), and `invalid` (SQL-like input, patient targeting/exports, non-finite numbers, empty/oversized/control-char inputs).
- **Privacy & security:** Zero DB reads during interpretation, original questions never echoed or persisted, predefined clarification messages only, strict JSON envelope (`{"question": "..."}`), exact same-origin enforcement, CSP-clean rendering (zero `innerHTML`, inline scripts/styles, or external URLs), and canonical `k >= 10` suppression preserved on execution.
- **Known limitations:** Conservative fixed grammar; cannot combine multiple diagnoses/medications/lab thresholds, negations, disjunctions, bounded time windows, or non-HbA1c lab synonyms; does not claim arbitrary natural-language understanding.

## Phase 5.3 Research Methodology Advisor (Deterministic, Not Generative AI)

Research Methodology Advisor ([methodology.py](src/cohortiq/research/methodology.py), `POST /api/research/methodology`, collapsible panel inside both **Research Studio** and **Research Lab**) produces structured, auditable, criteria-only research methodology guidance. It does **not** use generative AI, LLMs, external APIs, network requests, database reads, raw CSV files, or underlying cohort counts.

- **Disclaimer:** *"Deterministic research methodology guidance — not clinical advice or scientific validation."*
- **Strict input contract:** Accepts only structured `CohortQuerySpec` clinical criteria (rejecting free-text `name`/`description`, unknown keys, raw questions, SQL, counts, and patient-targeting filters with `400 INVALID_QUERY` and zero input echo).
- **Rule-based conditional sections (with stable `rule_id`s):** Research question summary, research design classification (`DESIGN_DESCRIPTIVE_COHORT` vs `DESIGN_TEMP_ANCHORED_COHORT`), population definition, clinical criteria (diagnosis, medication incl. metformin combination normalization, exact calendar age + March 1 leap-day rule, numeric observation), temporal definition (`strictly after`/`before` with same-day exclusion vs `any` vs N/A), distinct-patient counting methodology, supported vs not-supported interpretation guidance, methodological limitations (amber-styled in UI), explicitly non-executable future research suggestions, and privacy considerations (`k >= 10`, criteria-only generation, residual differencing risk).
- **Privacy & state isolation:** Guidance never inspects or depends on cohort size, never touches the canonical suppressed payload, clears stale guidance immediately when criteria change, and guards async responses with stale-token checks.

## Phase 5.4 Reproducible Research Reports

Reproducible Research Reports ([reporting.py](src/cohortiq/research/reporting.py), `POST /api/research/report`, integrated inside both **Research Lab** and **Research Studio**) convert validated clinical queries and authoritative server-side aggregate results into portable, privacy-guarded research documentation.

- **Authoritative execution & strict suppression:** Re-executes the validated query server-side through the existing read-only privacy guard (`execute_cohort_query`). Never trusts client-supplied counts, verification statuses, methodology text, or original free-text questions. For any cohort `< 10` (including `0`), returns the exact canonical 3-key suppressed response (`status`, `count=null`, `message`) — no report document, no fingerprint, no timestamp, and no metadata.
- **Released report contents (`report_schema_version = "1.0.0"`):** Report identification (UTC timestamp, `warehouse_run_id`, `warehouse_schema_version`, deterministic canonical query SHA-256 fingerprint `qfp_<sha256>`, synthetic dataset disclaimer), approved research objective, structured cohort definition table, released aggregate finding (distinct eligible patients only), reused deterministic methodology guidance & limitations, accurately scoped verification status, privacy safeguards, and reproducibility metadata (canonical validated query JSON without raw data, secrets, SQL, or patient sets).
- **Accurate verification scope:** Attaches `verified_current` only when the query exactly matches the canonical mandatory preset **and** `research_verification.json` matches the active `warehouse_run_id` with confirmed patient-set agreement. Non-mandatory/custom queries state explicitly that independent raw-CSV verification is not available for that specific query.
- **Export formats (client-side, zero new dependencies, not persisted server-side):**
  - **Printable HTML / Save as PDF** (`window.print()` with A4 `@media print` CSS hiding navigation, controls, and unrelated views).
  - **JSON** (`cohortiq-research-report.json`, temporary object URL revoked after download).
  - **Markdown** (`cohortiq-research-report.md`, safely escaped Markdown control characters, temporary object URL revoked after download).
- **Security & limitations:** Rejects free-text `name`/`description`, client-supplied `count`, raw `question`, unknown keys, and patient-targeting filters (`400 INVALID_QUERY`, zero echo). Preserves Host/Origin checks, `Cache-Control: no-store`, strict CSP, and zero `innerHTML`/inline styles/external URLs. Local hackathon demo only — no HIPAA, GDPR, or clinical compliance claims.
- **Replay limitation for masked custom criteria:** To prevent arbitrary string echo, unrecognized custom diagnosis codes, medication codes, generic ingredients, observation codes, or units are masked as `"<custom>"` in `reproducibility.canonical_query` (while `query_fingerprint` hashes the unmasked validated query). Reports containing `"<custom>"` therefore cannot be replayed directly from the exported JSON alone without supplying the original authorized code values.

## Privacy & Data Governance Notice

- Raw CSVs, SQLite databases (`data/processed/`), secret HMAC keys (`data/secrets/`), virtual environments, `.env*`, and `reports/private/` are excluded via `.gitignore`.
- Direct identifiers (`SSN`, `DRIVERS`, `PASSPORT`, names, `ADDRESS`, `CITY`, `COUNTY`, `ZIP`, `LAT`, `LON`, `ENCOUNTER`, `PAYER`, financial columns) are excluded via explicit column allowlists.
- `patients.Id` / `PATIENT` is replaced with a stable, domain-separated **HMAC-SHA256 pseudonym** (`pt_<sha256>`) using a persistent local secret key (`COHORTIQ_HMAC_KEY` env var or ignored `data/secrets/cohortiq_hmac.key`).
- **Pseudonymization is NOT equivalent to complete anonymization.** `patients.birth_date` is retained only inside the restricted local SQLite warehouse for exact age calculations and must never be exposed in public reports or researcher APIs.
- Public aggregate reports (`reports/etl_summary.*`, `reports/data_profile.*`) are guarded by regex checks blocking UUIDs, SSNs, and pseudonymous tokens.
- Free-text/sensitive text observations are redacted to `NULL` unless explicitly allowlisted.
