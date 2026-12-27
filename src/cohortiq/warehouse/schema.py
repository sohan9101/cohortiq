"""SQLite relational warehouse schema for CohortIQ (Phase 1).

Design principles:
- Only necessary clinical columns are stored; direct identifiers (names, SSN,
  driver licenses, passports, addresses, city/county/ZIP, lat/lon, encounter IDs,
  payer IDs, and unrestricted free text) are excluded via explicit allowlists.
- `patients.birth_date` is retained solely inside the restricted local warehouse
  for exact age-at-event calculations and must never be exported in public reports.
- Foreign keys are enforced (`PRAGMA foreign_keys = ON`).
- Indexes are created after bulk loading for fast ingestion and query performance.
"""

from __future__ import annotations

SCHEMA_VERSION = "1.0.0"

CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT,
    status TEXT NOT NULL,
    data_dir_label TEXT NOT NULL,
    pseudonym_key_source TEXT NOT NULL,
    source_rows_total INTEGER NOT NULL DEFAULT 0,
    accepted_rows_total INTEGER NOT NULL DEFAULT 0,
    rejected_rows_total INTEGER NOT NULL DEFAULT 0,
    duplicate_rows_removed INTEGER NOT NULL DEFAULT 0,
    corrected_rows_total INTEGER NOT NULL DEFAULT 0,
    elapsed_seconds REAL,
    peak_rss_mb REAL,
    db_size_bytes INTEGER,
    notes_json TEXT
);

CREATE TABLE IF NOT EXISTS patients (
    patient_key TEXT PRIMARY KEY,
    birth_date TEXT NOT NULL,
    death_date TEXT,
    is_deceased INTEGER NOT NULL DEFAULT 0 CHECK (is_deceased IN (0, 1)),
    gender TEXT,
    race TEXT,
    ethnicity TEXT,
    marital_status TEXT,
    source_row_number INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES pipeline_runs(run_id)
);

CREATE TABLE IF NOT EXISTS conditions (
    condition_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_key TEXT NOT NULL REFERENCES patients(patient_key),
    start_date TEXT NOT NULL,
    stop_date TEXT,
    code TEXT NOT NULL,
    description TEXT NOT NULL,
    has_invalid_interval INTEGER NOT NULL DEFAULT 0 CHECK (has_invalid_interval IN (0, 1)),
    source_row_number INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES pipeline_runs(run_id)
);

CREATE TABLE IF NOT EXISTS medications (
    medication_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_key TEXT NOT NULL REFERENCES patients(patient_key),
    start_date TEXT NOT NULL,
    stop_date TEXT,
    code TEXT NOT NULL,
    description TEXT NOT NULL,
    generic_name TEXT,
    is_metformin INTEGER NOT NULL DEFAULT 0 CHECK (is_metformin IN (0, 1)),
    is_combination_product INTEGER NOT NULL DEFAULT 0 CHECK (is_combination_product IN (0, 1)),
    mapping_status TEXT NOT NULL CHECK (mapping_status IN ('mapped', 'ingredient_match', 'unmapped')),
    reason_code TEXT,
    reason_description TEXT,
    dispenses INTEGER,
    was_stop_corrected INTEGER NOT NULL DEFAULT 0 CHECK (was_stop_corrected IN (0, 1)),
    source_row_number INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES pipeline_runs(run_id)
);

CREATE TABLE IF NOT EXISTS observations (
    observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_key TEXT NOT NULL REFERENCES patients(patient_key),
    observation_date TEXT NOT NULL,
    code TEXT NOT NULL,
    description TEXT NOT NULL,
    observation_type TEXT NOT NULL CHECK (observation_type IN ('numeric', 'text')),
    value_numeric REAL,
    value_text TEXT,
    is_value_redacted INTEGER NOT NULL DEFAULT 0 CHECK (is_value_redacted IN (0, 1)),
    unit_raw TEXT,
    unit_standardized TEXT,
    was_unit_converted INTEGER NOT NULL DEFAULT 0 CHECK (was_unit_converted IN (0, 1)),
    was_unit_sentinel INTEGER NOT NULL DEFAULT 0 CHECK (was_unit_sentinel IN (0, 1)),
    unit_status TEXT NOT NULL CHECK (
        unit_status IN (
            'canonical',
            'converted',
            'missing_allowed',
            'observed_unmapped_unit'
        )
    ),
    clinical_range_flag TEXT,
    source_row_number INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES pipeline_runs(run_id)
);

-- Restricted local administrative audit table (never stores raw IDs or raw rows).
CREATE TABLE IF NOT EXISTS audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES pipeline_runs(run_id),
    source_table TEXT NOT NULL,
    source_row_number INTEGER NOT NULL,
    disposition TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    action_taken TEXT NOT NULL,
    code TEXT,
    detail TEXT
);
"""

CREATE_INDEXES_SQL = """
-- Conditions indexes
CREATE INDEX IF NOT EXISTS idx_conditions_patient
    ON conditions(patient_key);
CREATE INDEX IF NOT EXISTS idx_conditions_code
    ON conditions(code);
CREATE INDEX IF NOT EXISTS idx_conditions_start_date
    ON conditions(start_date);
CREATE INDEX IF NOT EXISTS idx_conditions_patient_code_date
    ON conditions(patient_key, code, start_date);

-- Medications indexes
CREATE INDEX IF NOT EXISTS idx_medications_patient
    ON medications(patient_key);
CREATE INDEX IF NOT EXISTS idx_medications_code
    ON medications(code);
CREATE INDEX IF NOT EXISTS idx_medications_generic
    ON medications(generic_name);
CREATE INDEX IF NOT EXISTS idx_medications_metformin
    ON medications(is_metformin, patient_key, start_date);
CREATE INDEX IF NOT EXISTS idx_medications_start_date
    ON medications(start_date);
CREATE INDEX IF NOT EXISTS idx_medications_patient_code_date
    ON medications(patient_key, code, start_date);

-- Observations indexes
CREATE INDEX IF NOT EXISTS idx_observations_patient
    ON observations(patient_key);
CREATE INDEX IF NOT EXISTS idx_observations_code
    ON observations(code);
CREATE INDEX IF NOT EXISTS idx_observations_date
    ON observations(observation_date);
CREATE INDEX IF NOT EXISTS idx_observations_patient_code_date
    ON observations(patient_key, code, observation_date);

-- Audit indexes
CREATE INDEX IF NOT EXISTS idx_audit_run_table_reason
    ON audit_events(run_id, source_table, disposition, reason_code);
"""

WAREHOUSE_TABLES: tuple[str, ...] = (
    "pipeline_runs",
    "patients",
    "conditions",
    "medications",
    "observations",
    "audit_events",
)
