# CohortIQ

**A privacy-first clinical data engineering and research platform for reproducible, validated cohort analysis.**

*Clinical intelligence. Trusted by design.*

CohortIQ is a **Dumroo Hackathon** submission that transforms four raw synthetic clinical CSV datasets into a standardized, pseudonymized, reconciled, and queryable SQLite clinical data warehouse — paired with a hardened local REST API and a zero-dependency scientific research workspace.

---

## Key Achievements

All metrics below come directly from the latest authoritative aggregate reports ([`reports/etl_summary.json`](reports/etl_summary.json) and [`reports/research_verification.json`](reports/research_verification.json)) for warehouse run `3c6db7523a4c47b595715f012940a02c` (schema `1.0.0`):

| Metric | Verified Value | Unit / Clarification |
|---|---:|---|
| Authorized source datasets | **4** | `patients.csv`, `conditions.csv`, `medications.csv`, `observations.csv` |
| Source rows processed | **1,891,032** | Raw event & patient rows across 4 CSV files |
| Accepted warehouse rows | **1,875,143** | Stored in normalized SQLite tables |
| Distinct patients | **3,539** | Unique pseudonymized patients (event rows ≠ patients) |
| Rejected / quarantined rows | **14,640** | Incompatible eGFR `mL/min` unit (`LOINC 33914-3`) |
| Exact duplicate rows removed | **1,249** | Byte-identical rows deduplicated in `observations.csv` |
| Corrected accepted rows | **8,570** | **Subset of Accepted** (not additive in reconciliation) |
| Mandatory research question | **66** | Distinct eligible patients (`k ≥ 10`, released) |
| Independent verification | **Current & Agreed** | Raw-CSV verifier confirms identical eligible patient set (`66` vs `66`) |
| Temporal Privacy Verification | **Verified (`66` vs `66`)** | 3,539 / 3,539 nonzero patient offsets; 2,265,829 valid dates shifted; exact set agreement |
| Pipeline Resilience Lab | **8 / 8 Passed** | Isolated temporary warehouses on synthetic malformed inputs |
| Privacy Defense Simulator | **4 / 4 Passed** | Live HTTP security & canonical suppression checks |
| Third-party runtime dependencies | **0** | Python 3.11 standard library + SQLite + vanilla web stack |

> **Reconciliation formula:** `1,891,032 source = 1,875,143 accepted + 14,640 rejected/quarantined + 1,249 exact duplicates`. The **8,570** corrected rows (`70` medications + `8,500` unique observations) are already counted inside **Accepted**.

---

## Mandatory Research Question

> **How many patients aged 18 or over when they started metformin, with type 2 diabetes, had at least one HbA1c above 5.7% after their first metformin date?**

Implemented cohort semantics:

- **Type 2 diabetes:** SNOMED code `44054006` recorded on any calendar date.
- **Metformin exposure:** Normalized `is_metformin = 1` flag (RxNorm `860975` plus controlled case-insensitive ingredient matching for combination products in alternative datasets).
- **First metformin date:** Earliest valid `START` calendar date across all metformin rows for that patient (preserved even when an invalid `STOP < START` is normalized to `NULL`).
- **Age requirement:** Exact calendar-aware age `≥ 18` inclusive on the earliest valid metformin `START` date (March 1 leap-day birthday policy). Never approximated by dividing days by 365/365.25.
- **HbA1c observation:** LOINC code `4548-4`, standardized unit `%`, numeric value strictly `> 5.7%`.
- **Temporal rule:** Observation calendar date strictly **after** the first metformin calendar date (same-day excluded; source calendar dates preserved without host timezone conversion).
- **Counting & disclosure:** `COUNT(DISTINCT patient_key)` via `EXISTS` (zero row multiplication). Cohorts below `k = 10` are suppressed identically.

**Verified result:** **66 distinct eligible patients** on the current warehouse (`3c6db7523a4c47b595715f012940a02c`). An independent streaming raw-CSV verifier (`src/cohortiq/research/independent_verify.py`) independently recomputed the answer without reusing the SQL query logic and confirmed **exact eligible patient-set agreement** (`only_in_primary_count = 0`, `only_in_independent_count = 0`).

---

## Core Features

1. **Streaming ETL Pipeline** — Memory-efficient row-by-row ingestion of 1.89M+ CSV rows into SQLite with batched transactions, enforced foreign keys, post-load indexing, and atomic temp-to-target publish (`os.replace()`).
2. **Terminology & Unit Normalization** — Verified mapping of 135 RxNorm medication codes (26 unmapped left explicit, never guessed), code-specific canonical lab units (`[iU]/L → U/L`, Globulin `10834-0` `g/dL → g/L` using `Decimal('10')`), literal `'null'` unit sentinel handling, and eGFR `mL/min` quarantine.
3. **Privacy & Pseudonymization Engine** — Domain-separated HMAC-SHA256 pseudonymization (key stored outside Git), explicit column allowlists removing direct PII/geography/financial/encounter IDs, and allowlist redaction of 8,460 free-text observations.
4. **Parameterized Research Query Engine** — Read-only SQLite CTE queries using `EXISTS` for single- or multi-domain cohort definitions (`diagnosis`, `medication`, `age`, `laboratory`, `temporal_relation`).
5. **Reusable Research Presets** — Five built-in presets (`mandatory`, `type2_diabetes`, `metformin_patients`, `hba1c_gt_6_5`, `adult_metformin_hba1c_before`) executed live through the same generic engine (no cached counts).
6. **Independent Raw-CSV Verification** — Separate streaming verification path linked to `warehouse_run_id` that confirms exact eligible patient-set agreement for the mandatory research question.
7. **Hardened Local REST API** — Standard-library `ThreadingHTTPServer` bound to loopback (`127.0.0.1`) with explicit route/method allowlists, strict JSON parsing, exact same-origin Host/Origin port validation, restrictive CSP, `Cache-Control: no-store`, explicit static asset manifest, and no-echo structured logging.
8. **Clinical Intelligence Workspace** — Zero-dependency dashboard featuring the **Crimson Precision** (light) and **Crimson Noir** (dark) dual theme, collapsible sticky desktop sidebar, responsive layouts, accessible focus states, and native SVG visualizations.
9. **Research Lab** — Interactive preset selector and validated two-column custom cohort builder with sticky desktop result panel, dependent filter disabling, stale-result clearing, and race-condition guards.
10. **Research Studio (Deterministic)** — Local, rule-based natural-language-to-criteria interpreter (*not* generative AI/LLM) supporting an explicit allowlisted grammar, four explicit outcomes (`ready`, `needs_clarification`, `unsupported`, `invalid`), zero auto-execution, and explicit handoff to execution or Research Lab.
11. **Research Methodology Advisor (Deterministic)** — Fixed, auditable rule-based methodology guidance (10 sections, stable `rule_id`s) generated solely from validated query criteria with zero DB access and zero clinical/causal claims.
12. **Reproducible Research Reports** — On-demand, privacy-guarded reports generated server-side with canonical SHA-256 query fingerprints (`qfp_<sha256>`), scoped verification status (`verified_current` vs `historical_or_unverified` vs `custom_query`), canonical suppression for `k < 10`, and client-side **Print / Save as PDF**, **Download JSON**, and **Download Markdown** exports.
13. **Data Quality & Reconciliation View** — Live per-table reconciliation chart, corrected-subset framing, medication row-vs-code coverage explanation, lab normalization KPIs, and quarantine audit summary.
14. **Pipeline Resilience Lab** — Eight isolated, real ETL failure-handling scenarios (invalid calendar date, orphan patient, exact duplicate, incompatible eGFR unit, `STOP < START`, literal `'null'` unit, unknown medication code, non-allowlisted free text) plus an 11-domain alternative synthetic dataset reusability validator running solely in ephemeral temporary directories.
15. **Interactive Privacy Defense Simulator** — Four live API safety checks demonstrating rejection of patient targeting, SQL injection strings, invalid operators (`LIKE`), and canonical small-cohort suppression (`SYNTHETIC_SUPPRESS_DEMO`).
16. **Dual Theme & Print Styling** — Editorial **Crimson Precision** (light) and **Crimson Noir** (dark) CSS custom-property palettes with A4 `@media print` report styling and zero external fonts or CDNs.

---

## Architecture

CohortIQ separates the **main analytical pipeline**, the **independent raw-CSV verification path**, and the **isolated Pipeline Resilience Lab** so verification and bad-input testing never pollute or depend on the primary query engine or warehouse:

```mermaid
flowchart TD
    subgraph Main["Main Analytical Pipeline"]
        RAW["Authorized Raw CSVs\n(data/raw/ — gitignored)"]
        ETL["Streaming ETL & Normalization\n(src/cohortiq/etl/)"]
        PRIV["HMAC-SHA256 Pseudonymizer\n& PII Allowlist Filter"]
        DB[("SQLite Clinical Warehouse\n(data/processed/cohortiq.db, read-only for queries)")]
        QE["Parameterized Query Engine\n& k >= 10 Privacy Guard"]
        API["Hardened Loopback REST API\n(ThreadingHTTPServer, 127.0.0.1)"]
        UI["Clinical Intelligence Dashboard\n(HTML / CSS / Vanilla JS / Native SVG)"]
    end

    subgraph Verify["Independent Verification Path"]
        IV["Streaming Raw-CSV Verifier\n(independent_verify.py)"]
        VREP["Aggregate Verification Report\n(reports/research_verification.json)"]
    end

    subgraph Res["Isolated Pipeline Resilience Lab"]
        SYN["Deterministic Synthetic Fixtures\n(fixtures.py — zero real rows)"]
        TMP[("Ephemeral TempDir\nSQLite DB + Temp HMAC Key")]
        RUN["Resilience Runner\n(8 scenarios + alt dataset)"]
    end

    RAW --> ETL --> PRIV --> DB
    DB -->|"mode=ro"| QE
    QE --> API
    VREP --> API
    API --> UI

    RAW --> IV
    DB -.->|"run_id & internal key comparison"| IV
    IV --> VREP

    SYN --> RUN --> TMP
    RUN -.->|"POST /api/resilience/run\n(allowlisted summary only)"| API
```

---

## Technology Stack

| Layer | Technology |
|---|---|
| Language & Runtime | Python `3.11.5` (standard library only) |
| Database | SQLite `3.42.0` (`sqlite3`, WAL/foreign keys, `mode=ro` query connections) |
| REST API | `http.server.ThreadingHTTPServer` & `BaseHTTPRequestHandler` |
| Frontend | HTML5, CSS3 custom properties, Vanilla JavaScript (ES6+), Native SVG |
| Privacy & Crypto | `hmac`, `hashlib` (HMAC-SHA256 & BLAKE2b), `secrets` |
| Precision Math | `decimal.Decimal` (exact lab unit conversions) |
| Testing | Python standard-library `unittest` (15 modules, 71 automated tests) |
| Third-party Runtime Packages | **None (`0`)** |

---

## Repository Structure

```text
CohortIQ/
├── .gitignore
├── AI_LOG.md                               # Transparent AI engineering & decision log
├── README.md                               # Submission documentation
├── pyproject.toml                          # Package metadata (src layout)
├── requirements.txt                        # Documents zero third-party runtime deps
├── data/                                   # Gitignored — NEVER committed
│   ├── raw/                                # Authorized synthetic source CSV files
│   ├── processed/                          # Published SQLite warehouse (cohortiq.db)
│   └── secrets/                            # Auto-generated local HMAC key (gitignored)
├── reports/
│   ├── .gitkeep
│   ├── data_profile.json / .md             # Phase 0 aggregate profiling reports
│   ├── etl_summary.json / .md              # Phase 1 aggregate reconciliation reports
│   ├── research_verification.json          # Run-linked independent verification report
│   ├── temporal_privacy_verification.json  # Date-shifting bonus aggregate verification report
│   └── private/                            # Gitignored — restricted artifacts
├── scripts/
│   ├── profile_data.py                     # CLI: privacy-safe raw CSV profiler
│   ├── run_pipeline.py                     # CLI: streaming ETL & atomic DB publish
│   ├── run_research.py                     # CLI: research queries & independent verify
│   ├── run_server.py                       # CLI: loopback REST API & dashboard launcher
│   └── verify_temporal_privacy.py          # CLI: isolated date-shifting bonus verification
├── src/cohortiq/
│   ├── __init__.py
│   ├── config.py                           # Paths, expected schemas, terminology constants
│   ├── profiler.py                         # Profiler CLI, RSS helper, UUID leak guard
│   ├── profiler_stdlib.py                  # Streaming CSV + temp SQLite dedup profiler
│   ├── api/
│   │   ├── report_service.py               # Allowlisted metadata & report loaders
│   │   ├── responses.py                    # Canonical released/suppressed/error JSON
│   │   ├── routes.py                       # Explicit allowlist of API routes
│   │   ├── security.py                     # Host/Origin/CSP, strict JSON, asset manifest
│   │   └── server.py                       # ThreadingHTTPServer (backlog=64) & handler
│   ├── dashboard/static/
│   │   ├── app.css                         # Crimson Precision / Crimson Noir design system
│   │   ├── app.js                          # Safe DOM dashboard logic (zero innerHTML)
│   │   ├── favicon.svg                     # Brand shield icon
│   │   └── index.html                      # 8-view application shell
│   ├── etl/
│   │   ├── audit.py                        # Audit events, reconciliation, report writers
│   │   ├── ingestion.py                    # Streaming CSV readers + disk-backed dedup
│   │   ├── normalization.py                # RxNorm medication & lab unit normalizers
│   │   ├── pipeline.py                     # ETL orchestration & atomic publish
│   │   ├── privacy.py                      # HMAC-SHA256 pseudonymizer & allowlists
│   │   └── validation.py                   # Header, date, decimal, integer validators
│   ├── privacy/
│   │   ├── __init__.py
│   │   └── temporal_shift.py               # Deterministic age-preserving date shifting
│   ├── research/
│   │   ├── cohort.py                       # Read-only query execution + query plan
│   │   ├── independent_verify.py           # Isolated raw-CSV mandatory verifier
│   │   ├── interpreter.py                  # Deterministic rule-based question interpreter
│   │   ├── methodology.py                  # Deterministic rule-based methodology advisor
│   │   ├── models.py                       # CohortQuerySpec strict validation model
│   │   ├── presets.py                      # 5 named clinical research presets
│   │   ├── privacy_guard.py                # k >= 10 suppression & output safety guards
│   │   ├── query_builder.py                # Parameterized SQL compiler & safe explanations
│   │   └── reporting.py                    # Reproducible research report generator
│   ├── resilience/
│   │   ├── fixtures.py                     # Deterministic synthetic CSV fixtures
│   │   └── runner.py                       # Isolated 8-scenario + alt-dataset runner
│   └── warehouse/
│       ├── database.py                     # Connection lifecycle, FK/integrity checks
│       └── schema.py                       # SQLite DDL & post-load indexes
└── tests/                                  # 15 unittest modules (71 automated tests)
    ├── test_api.py
    ├── test_api_security.py
    ├── test_ingestion.py
    ├── test_interpreter.py
    ├── test_methodology.py
    ├── test_normalization.py
    ├── test_pipeline.py
    ├── test_privacy.py
    ├── test_privacy_guard.py
    ├── test_profiler.py
    ├── test_query_builder.py
    ├── test_reporting.py
    ├── test_research.py
    ├── test_resilience.py
    └── test_temporal_shift.py
```

---

## Quickstart

No third-party package installation is required. Only **Python 3.11+** and the authorized synthetic dataset are needed.

> **Dataset placement:** Place `patients.csv`, `conditions.csv`, `medications.csv`, and `observations.csv` inside `data/raw/`. Raw datasets are gitignored and never bundled in the repository.

### Windows (PowerShell)

```powershell
# 1. Create and activate a virtual environment (no pip install needed)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Optional: profile the raw CSV datasets (privacy-safe aggregate report)
.\.venv\Scripts\python.exe scripts\profile_data.py --data-dir data\raw --output-dir reports

# 3. Build the normalized, pseudonymized SQLite warehouse
.\.venv\Scripts\python.exe scripts\run_pipeline.py --data-dir data\raw --db-path data\processed\cohortiq.db --reports-dir reports

# 4. Run the mandatory research question and independent raw-CSV verification
.\.venv\Scripts\python.exe scripts\run_research.py --db-path data\processed\cohortiq.db --preset mandatory --explain-plan
.\.venv\Scripts\python.exe scripts\run_research.py --db-path data\processed\cohortiq.db --verify-independent --raw-dir data\raw --output-json reports\research_verification.json

# 5. Optional bonus: isolated Temporal Privacy Verification (patient date shifting)
.\.venv\Scripts\python.exe scripts\verify_temporal_privacy.py --raw-dir data\raw --orig-db-path data\processed\cohortiq.db --output-json reports\temporal_privacy_verification.json

# 6. Launch the local dashboard and REST API (loopback only)
.\.venv\Scripts\python.exe scripts\run_server.py --db-path data\processed\cohortiq.db --reports-dir reports --host 127.0.0.1 --port 8000
```

### macOS / Linux

```bash
# 1. Create and activate a virtual environment (no pip install needed)
python3.11 -m venv .venv
source .venv/bin/activate

# 2. Optional: profile raw CSV datasets
python scripts/profile_data.py --data-dir data/raw --output-dir reports

# 3. Build the SQLite warehouse
python scripts/run_pipeline.py --data-dir data/raw --db-path data/processed/cohortiq.db --reports-dir reports

# 4. Run mandatory query and independent verification
python scripts/run_research.py --db-path data/processed/cohortiq.db --preset mandatory --explain-plan
python scripts/run_research.py --db-path data/processed/cohortiq.db --verify-independent --raw-dir data/raw --output-json reports/research_verification.json

# 5. Optional bonus: isolated Temporal Privacy Verification (patient date shifting)
python scripts/verify_temporal_privacy.py --raw-dir data/raw --orig-db-path data/processed/cohortiq.db --output-json reports/temporal_privacy_verification.json

# 6. Launch the local dashboard and REST API (loopback only)
python scripts/run_server.py --db-path data/processed/cohortiq.db --reports-dir reports --host 127.0.0.1 --port 8000
```

Then open **`http://127.0.0.1:8000`** in your browser.

> **Note:** CLI flags above were verified directly against `argparse` definitions in `scripts/*.py` and `src/cohortiq/profiler.py`. A fresh end-to-end clone-from-zero execution was not separately run during feature freeze; existing warehouse and reports were preserved unchanged.

---

## Dashboard Usage

The local workspace organizes **8 views** into three navigation groups, with a **light/dark theme toggle** (Crimson Precision / Crimson Noir) and a **collapsible desktop sidebar**:

- **Workspace**
  - **Overview** — Featured mandatory research question card (*Run Live Query* / *Open in Research Lab*), KPI strip, source-to-warehouse reconciliation donut chart, accepted event-row chart (explicitly distinguishing rows from patients), and pipeline runtime/memory/storage stats.
  - **Research Lab** — Selectable preset list (`mandatory` highlighted), two-column custom cohort builder with contextual filter disabling, sticky desktop result panel, collapsible **Methodology Advisor**, and **Generate Research Report** preview/export (PDF print, JSON, Markdown).
  - **Research Studio** — Deterministic rule-based question composer with character counter, suggested examples (populate only), explicit `ready` / `needs_clarification` / `unsupported` / `invalid` feedback, criteria preview, explicit confirmation before execution, **Methodology Advisor**, and **Report Export**.
- **Data & Trust**
  - **Data Quality** — Per-table reconciliation breakdown, corrected-subset framing, medication row-vs-code coverage, decimal unit conversions, eGFR quarantine rationale, literal `'null'` unit marker explanation, and redacted free-text observation counts.
  - **Resilience Lab** — Execute any individual malformed-input scenario or all 8 scenarios at once inside isolated temporary directories, inspecting expected vs actual outcomes, audit reason codes, and reconciliation metrics.
  - **Privacy & Safety** — Live 4-check **Privacy Defense Simulator** alongside suppression threshold (`k = 10`), excluded identifier list, restricted local field notice, known limitations, and recommended future mitigations.
  - **Verification** — Dual-path SVG verification diagram, current-run linkage badge, threshold-gated Primary SQL vs Independent Raw CSV cards, and exact patient-set agreement status.
- **Resources**
  - **Documentation** — Mandatory research rules, calendar-aware age & leap-day policy, end-to-end architecture diagram, API reference table, and reproducible CLI commands.

---

## REST API Reference

The local server binds exclusively to loopback (`127.0.0.1`, `localhost`, or `::1`), enforces exact same-origin `Host`/`Origin` port matching, serves static assets solely from an explicit manifest (`index.html`, `app.css`, `app.js`, `favicon.svg`, `favicon.ico`), rejects unknown routes/methods/fields, caps JSON bodies at `16 KiB`, disallows duplicate JSON keys and `NaN`/`Infinity`, and applies strict headers (`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, and a strict `Content-Security-Policy` with zero inline script/style allowance).

No authentication is implemented because this is a local loopback hackathon server (see *Limitations*).

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Serves approved dashboard shell (`index.html`) |
| `GET` | `/api/health` | Warehouse readiness & schema compatibility (`503` if unavailable) |
| `GET` | `/api/overview` | Reconciliation totals, threshold-gated patient count, event-row counts, runtime, verification status |
| `GET` | `/api/presets` | Five preset definitions & descriptions (no cached counts) |
| `POST` | `/api/research/preset` | Execute a named preset (`{"preset":"mandatory"}`) |
| `POST` | `/api/research/query` | Execute a validated custom `CohortQuerySpec` JSON payload |
| `POST` | `/api/research/interpret` | Deterministic question interpretation (`{"question":"..."}`) — never executes SQL |
| `POST` | `/api/research/methodology` | Deterministic methodology guidance from validated query criteria |
| `POST` | `/api/research/report` | Privacy-guarded reproducible research report (returns canonical suppression if `k < 10`) |
| `GET` | `/api/quality` | Allowlisted ETL reconciliation, medication coverage, and lab normalization summaries |
| `GET` | `/api/privacy` | Disclosure threshold, pseudonymization policy, excluded identifiers, and limitations |
| `GET` | `/api/verification` | Current-run-linked independent mandatory verification summary (threshold-gated) |
| `GET` | `/api/resilience/scenarios` | Allowlisted definitions for the 8 synthetic resilience scenarios |
| `POST` | `/api/resilience/run` | Execute one (`{"scenario":"..."}`) or all (`{"run_all":true}`) isolated scenarios (`Semaphore(1)`) |

### Response Examples

**Released cohort (`count ≥ 10`):**

```json
{
  "status": "released",
  "count": 66,
  "explanation": "Distinct patients with type 2 diabetes (SNOMED 44054006), normalized metformin exposure, age >= 18 at earliest metformin START, and at least one HbA1c (LOINC 4548-4, %) > 5.7 strictly after earliest metformin START."
}
```

**Canonical suppressed cohort (`0 ≤ count < 10`):**

```json
{
  "status": "suppressed",
  "count": null,
  "message": "Result withheld because it does not meet the minimum cohort size."
}
```

Every count from `0` through `9` produces the exact same 3-key response body, omitting execution timing metadata, hidden counts, query fingerprints, and report timestamps.

---

## Data Engineering & Quality Summary

From [`reports/etl_summary.json`](reports/etl_summary.json) (ETL runtime `101.66 s`, peak RSS `166.18 MB`, DB size `821.77 MB`, `0` foreign-key violations, `PRAGMA integrity_check = ok`):

| Table | Source Rows | Accepted Rows | Rejected / Quarantined | Exact Duplicates | Corrected (Subset of Accepted) |
|---|---:|---:|---:|---:|---:|
| `patients` | 3,539 | 3,539 | 0 | 0 | 0 |
| `conditions` | 35,874 | 35,874 | 0 | 0 | 0 |
| `medications` | 371,210 | 371,210 | 0 | 0 | 70 |
| `observations` | 1,480,409 | 1,464,520 | 14,640 | 1,249 | 8,500 |
| **Total** | **1,891,032** | **1,875,143** | **14,640** | **1,249** | **8,570** |

Key normalization & quality actions:

- **Chronology preservation:** 70 medication rows with `STOP < START` preserve their valid `START` date; invalid `STOP` is normalized to `NULL` (`STOP_BEFORE_START`).
- **Incompatible unit quarantine:** 14,640 eGFR rows (`LOINC 33914-3`) reported in `mL/min` rather than `mL/min/{1.73_m2}` are quarantined without unverified BSA conversion (`INCOMPATIBLE_UNIT_EGFR_ML_MIN`).
- **Exact decimal unit conversions (40 rows):** `[iU]/L → U/L` for `1742-6` (10), `1920-8` (10), and `6768-6` (10); Globulin `10834-0` `g/dL → g/L` × `Decimal('10')` (10).
- **Literal `'null'` unit markers:** 1,539 rows on `69453-9` normalized from literal string `'null'` to SQL `NULL` (`UNIT_SENTINEL_NULL`, separate from 51,831 blank units).
- **Free-text observation redaction:** 8,460 rows across 11 non-allowlisted / sensitive codes redacted to `NULL` (`NON_ALLOWLISTED_TEXT_VALUE`). Note: all 1,539 `69453-9` rows received both `UNIT_SENTINEL_NULL` and `NON_ALLOWLISTED_TEXT_VALUE` events (`40 + 1,539 + 8,460 = 10,039` events on `8,500` unique accepted rows).
- **HbA1c preservation:** All numeric `4548-4` values are retained unclipped, including 9,908 rows flagged `below_typical_clinical_range` (`2.3–3.9%`).
- **Medication coverage:** 135 mapped RxNorm codes cover **368,475 / 371,210 rows (99.26% row coverage)** and **135 / 161 unique codes (83.85% code coverage)**. The 26 unmapped codes (2,735 rows, primarily brand-only contraceptive packs, vitamins/supplements, and multi-ingredient products) are intentionally left unmapped rather than guessed. Metformin (`860975`) accounts for 28,065 rows.

---

## Privacy, Security & Honest Limitations

### Protections Implemented
- **HMAC-SHA256 pseudonymization** with domain separation (`pt_<64-hex>`) using a local secret key stored outside Git (`data/secrets/cohortiq_hmac.key`, overridable via `COHORTIQ_HMAC_KEY`).
- **Direct identifier removal:** Excludes `SSN`, `DRIVERS`, `PASSPORT`, names, `BIRTHPLACE`, street address, city, state, county, ZIP, coordinates, encounter IDs, payer IDs, cost fields, and non-allowlisted free text from the warehouse.
- **Minimum cohort threshold (`k = 10`):** Identical 3-key suppressed response body for all counts `0–9`; suppressed response bodies omit execution timing metadata.
- **Restricted local `birth_date`:** Retained strictly inside the local warehouse solely for exact calendar-age calculation; never returned by the API or reports.
- **Defense in depth:** Read-only SQLite connections, parameterized SQL only, strict JSON parsing, zero `innerHTML`/inline scripts/inline styles/external requests, explicit static asset manifest, and no-echo structured logging.

### Honest Limitations (Not Production-Ready / Not Compliant)
- **Pseudonymization ≠ anonymization:** Keyed HMAC pseudonyms are still pseudonymous data, not irreversibly anonymized data.
- **Repeated-query differencing risk:** Threshold suppression (`k = 10`) alone does **not** prevent differencing attacks across overlapping cohort queries.
- **HTTP timing side channels:** Response latency is **not** padded in this local demonstration server.
- **No authentication, RBAC, or TLS:** Omitted intentionally for single-user loopback (`127.0.0.1`) hackathon demonstration; mandatory for any multi-user or networked deployment.
- **No regulatory compliance claim:** CohortIQ does **not** claim HIPAA, GDPR, or production healthcare certification.
- **Deterministic NLP scope:** Research Studio is a conservative rule-based interpreter — *not* generative AI or general-purpose natural-language understanding.
- **Clinical non-advice:** Outputs are descriptive aggregate counts only and do not establish causation, adherence, efficacy, or clinical recommendations.

### Proposed Future Mitigations for Repeated-Query Differencing

> **Important:** The controls below are **proposed future protections** — they are **not** implemented in this local hackathon demonstration.

1. **Query history and auditing:** Persist tamper-evident per-researcher query logs (storing canonical criteria fingerprints and timestamps, never raw PHI) to detect systematic probing sequences.
2. **Restricting highly overlapping queries:** Compare each new cohort request against recent queries to block or flag narrow-delta pairs (query-set-size / overlap controls) that could isolate suppressed subgroups by subtraction.
3. **Privacy budgets / differential privacy:** Apply appropriately calibrated noise (e.g., Laplace or Gaussian mechanisms) with per-user or per-study epsilon budgets so cumulative disclosure stays formally bounded.
4. **Researcher access controls and governance:** Enforce strong authentication, role-based access control (RBAC), institutional review approval, and rate limiting before exposing cohort query endpoints to multiple users.

---

## Hackathon Bonus Completions

### Bonus 1 — Temporal Privacy Verification (Patient-Specific Date Shifting)

CohortIQ implements an isolated, optional deterministic date-shifting pipeline ([`src/cohortiq/privacy/temporal_shift.py`](src/cohortiq/privacy/temporal_shift.py) and [`scripts/verify_temporal_privacy.py`](scripts/verify_temporal_privacy.py)) that shifts every patient's calendar dates consistently across all four CSV files without modifying the original source files, warehouse, reports, or HMAC key.

- **Verified date-field inventory (from actual CSV headers):**
  - `patients.csv`: `BIRTHDATE`, `DEATHDATE`
  - `conditions.csv`: `START`, `STOP`
  - `medications.csv`: `START`, `STOP`
  - `observations.csv`: `DATE`
- **Deterministic secret-derived offsets:** Derives a domain-separated subkey (`cohortiq:v1:temporal_shift:subkey`) from the existing HMAC secret via HMAC-SHA256 and produces one deterministic **nonzero** integer-day offset per patient within `±365` days. Same source + secret reproduces byte-identical shifted CSVs; individual offsets and mappings are never exported or logged.
- **Literal calendar-date preservation:** Date-only values stay date-only (`YYYY-MM-DD`). Timestamp values shift only their literal calendar date while preserving time-of-day, fractional seconds, and `Z`/offset suffixes verbatim (no UTC or local timezone conversion). Blank optional dates and invalid dates are preserved verbatim for standard ETL validation.
- **Calendar-age preservation strategy:** Because shifting both birth date and initiation date by the same day count can change exact calendar age near leap years or birthdays, candidate selection rejects any offset that overflows date bounds (`0001-01-01..9999-12-31`) or flips a patient's `age ≥ 18` classification on their earliest valid metformin `START` date (March 1 leap-day rule). Fails explicitly (`NoValidOffsetError`) rather than silently assigning zero offsets.
- **Verified full-dataset result** ([`reports/temporal_privacy_verification.json`](reports/temporal_privacy_verification.json), `167.4 s`):
  - **3,539 / 3,539** patients assigned valid nonzero offsets (`0` zero offsets, `100%` consistent across all 4 files).
  - **2,265,829** valid date fields shifted (`35,826` blank dates preserved; `0` invalid dates).
  - **215 / 215** metformin patients preserved exact `age ≥ 18` eligibility (`0` violations).
  - **0** violations across `215` earliest-metformin checks, `9,618` HbA1c-vs-metformin temporal pairs, and `373,258` `START`/`STOP` pairs.
  - **Original warehouse mandatory count:** `66` (released).
  - **Shifted warehouse mandatory count:** `66` (released).
  - **Shifted independent raw-CSV verifier count:** `66` (released).
  - **Internal eligible patient-set agreement:** `original_vs_shifted_sets_agree = true`, `shifted_sql_vs_independent_raw_agree = true`.
  - **Temporary artifacts cleaned:** `true` (ordinary filesystem deletion inside `tempfile.TemporaryDirectory`, not forensic erasure); original warehouse & HMAC key verified unchanged.
- **Limitations:** Date shifting reduces literal-date linkage risk but does **not** guarantee anonymization (intervals, demographics, and clinical sequences remain quasi-identifiers). Age preservation is validated specifically for the mandatory `age ≥ 18` threshold, not arbitrary age cutoffs.

### Bonus 2 — Original Feature & Inspiration

CohortIQ pairs the warehouse with **Intelligent Research Studio**, **Research Methodology Advisor**, and **Reproducible Research Reports**:

- **Inspiration:** Clinical researchers often understand the medical question they want to ask (*"adult T2D patients on metformin with post-initiation HbA1c > 5.7%"*) but face friction translating clinical intent into parameterized SQL/API filters without accidentally introducing methodology mistakes or privacy leaks.
- **Why deterministic instead of unrestricted AI SQL:** Instead of passing questions to an external LLM or executing generated SQL, Research Studio uses a local, auditable, rule-based interpreter that maps an allowlisted clinical grammar into a strictly validated `CohortQuerySpec`, requires explicit user confirmation before executing, explains methodological limitations via deterministic rules, and emits privacy-guarded reproducible reports.

---

## Testing & Reproducibility

CohortIQ includes **15 standard-library `unittest` modules (71 automated tests)** covering profiling, ingestion, validation, normalization, privacy, ETL pipeline, temporal date shifting, query builder, privacy guard, research engine, REST API, API security, Resilience Lab, deterministic interpreter, Methodology Advisor, and reproducible reporting.

```powershell
# Windows PowerShell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q src scripts tests
```

```bash
# macOS / Linux
PYTHONPATH=src python -m unittest discover -s tests -v
python -m compileall -q src scripts tests
```

**Stabilization note (Phase 7.2):** `CohortIQHTTPServer` sets `request_queue_size = 64` (up from Python's inherited `TCPServer` default of `5`) to prevent intermittent loopback TCP connection timeouts under concurrent requests. Verified with `10/10` consecutive runs of `test_concurrent_requests_safe` and full-suite regression runs (71/71 passing after adding Temporal Privacy Verification tests).

**Browser QA limitation:** Automated Chrome DevTools browser checks remain unavailable in this environment (`DevToolsActivePort` missing). The product owner visually approved the **Crimson Precision** / **Crimson Noir** dashboard locally, and no automated screenshots or browser metrics were fabricated.

---

## Future Scope

- Authentication, role-based access control (RBAC), audit trails, and TLS termination for multi-user deployment.
- Query-history overlap detection, complementary suppression, and differential privacy budgets to mitigate differencing attacks.
- Response-time padding / constant-window execution for stronger side-channel protection.
- Human-in-the-loop clinical review for the 26 unmapped medication codes and 14,640 quarantined eGFR (`mL/min`) measurements (if BSA data becomes available).
- Expanded allowlisted SNOMED, RxNorm, and LOINC terminology dictionaries plus optional differential longitudinal cohort definitions.
- Smaller internal integer foreign keys in SQLite to reduce the `821.77 MB` warehouse footprint.

---

## Author & AI Transparency

- **Author:** Sohan Kambale
- **Event:** Dumroo Hackathon
- **AI-assisted engineering log:** All architectural shifts, bug catches, mistakes corrected, design iterations, audit results, and verification limitations are transparently documented in [`AI_LOG.md`](AI_LOG.md).
