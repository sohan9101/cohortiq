"""Row-level audit writer, reconciliation verifier, and privacy-safe report renderer."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cohortiq.etl.privacy import assert_privacy_safe_report

AUDIT_BATCH_SIZE = 5_000


@dataclass
class TableReconciliation:
    """Reconciliation counters for one source CSV table.

    Invariant: `source_rows == accepted_rows + rejected_rows + duplicate_rows_removed`.
    `corrected_rows` is a subset of `accepted_rows`.
    """

    source_rows: int = 0
    accepted_rows: int = 0
    rejected_rows: int = 0
    duplicate_rows_removed: int = 0
    corrected_rows: int = 0
    missing_optional_counts: Counter[str] = field(default_factory=Counter)
    reason_counts: Counter[tuple[str, str]] = field(default_factory=Counter)

    def assert_reconciled(self, table_name: str) -> None:
        total_accounted = self.accepted_rows + self.rejected_rows + self.duplicate_rows_removed
        if self.source_rows != total_accounted:
            raise RuntimeError(
                f"Reconciliation mismatch for {table_name}: "
                f"source_rows={self.source_rows} != accepted({self.accepted_rows}) "
                f"+ rejected({self.rejected_rows}) + duplicates({self.duplicate_rows_removed}) "
                f"= {total_accounted}"
            )
        if self.corrected_rows > self.accepted_rows:
            raise RuntimeError(
                f"Reconciliation error for {table_name}: "
                f"corrected_rows ({self.corrected_rows}) exceeds accepted_rows ({self.accepted_rows})"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_rows": self.source_rows,
            "accepted_rows": self.accepted_rows,
            "rejected_rows": self.rejected_rows,
            "duplicate_rows_removed": self.duplicate_rows_removed,
            "corrected_rows": self.corrected_rows,
            "reconciled": (
                self.source_rows
                == self.accepted_rows + self.rejected_rows + self.duplicate_rows_removed
            ),
            "missing_optional_fields": dict(sorted(self.missing_optional_counts.items())),
            "audit_reason_counts": [
                {"disposition": disp, "reason_code": reason, "count": cnt}
                for (disp, reason), cnt in sorted(self.reason_counts.items())
            ],
        }


class AuditRecorder:
    """Buffers row-level restricted audit events (no PII/raw rows) and tracks aggregates."""

    def __init__(self, conn: sqlite3.Connection, run_id: str) -> None:
        self._conn = conn
        self._run_id = run_id
        self._buffer: list[tuple[str, str, int, str, str, str, str | None, str | None]] = []
        self.tables: dict[str, TableReconciliation] = defaultdict(TableReconciliation)

    def record_event(
        self,
        *,
        source_table: str,
        source_row_number: int,
        disposition: str,
        reason_code: str,
        action_taken: str,
        code: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Record one safe row-level audit event (NEVER pass patient IDs or raw rows)."""
        self.tables[source_table].reason_counts[(disposition, reason_code)] += 1
        self._buffer.append(
            (
                self._run_id,
                source_table,
                source_row_number,
                disposition,
                reason_code,
                action_taken,
                code,
                detail,
            )
        )
        if len(self._buffer) >= AUDIT_BATCH_SIZE:
            self.flush()

    def record_missing_optional(self, source_table: str, column_name: str) -> None:
        self.tables[source_table].missing_optional_counts[column_name] += 1

    def flush(self) -> None:
        if not self._buffer:
            return
        self._conn.executemany(
            """
            INSERT INTO audit_events (
                run_id, source_table, source_row_number,
                disposition, reason_code, action_taken, code, detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            self._buffer,
        )
        self._buffer.clear()

    def assert_all_reconciled(self) -> None:
        for table_name, rec in self.tables.items():
            rec.assert_reconciled(table_name)

    def totals(self) -> dict[str, int]:
        return {
            "source_rows_total": sum(t.source_rows for t in self.tables.values()),
            "accepted_rows_total": sum(t.accepted_rows for t in self.tables.values()),
            "rejected_rows_total": sum(t.rejected_rows for t in self.tables.values()),
            "duplicate_rows_removed": sum(t.duplicate_rows_removed for t in self.tables.values()),
            "corrected_rows_total": sum(t.corrected_rows for t in self.tables.values()),
        }


def render_etl_markdown(summary: dict[str, Any]) -> str:
    """Render a privacy-safe aggregate Markdown ETL reconciliation report."""
    totals = summary["totals"]
    lines: list[str] = [
        "# CohortIQ — Phase 1 ETL Reconciliation Report",
        "",
        f"- **Run ID:** `{summary['run_id']}`",
        f"- **Schema version:** `{summary['schema_version']}`",
        f"- **Status:** `{summary['status']}`",
        f"- **Generated (UTC):** `{summary['finished_at_utc']}`",
        f"- **Runtime:** `{summary['performance']['elapsed_seconds']} s`",
        f"- **Peak RSS:** `{summary['performance'].get('peak_rss_mb')} MB`",
        f"- **Database size:** `{summary['performance']['db_size_mb']} MB`",
        f"- **Pseudonym key source:** `{summary['privacy']['pseudonym_key_source']}`",
        f"- **All tables reconciled:** `{summary['all_reconciled']}`",
        "",
        "> Privacy notice: This aggregate report contains no individual records, original patient IDs, birth dates, pseudonymous tokens, or raw source error text. Pseudonymization inside the restricted local SQLite warehouse is NOT equivalent to complete anonymization.",
        "",
        "## Source vs Accepted / Rejected / Duplicate Reconciliation",
        "",
        "| Table | Source Rows | Accepted | Rejected | Duplicates Removed | Corrected (subset of Accepted) | Reconciled |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for table_name in ("patients", "conditions", "medications", "observations"):
        t = summary["tables"].get(table_name)
        if not t:
            continue
        lines.append(
            f"| `{table_name}` | {t['source_rows']:,} | {t['accepted_rows']:,} | "
            f"{t['rejected_rows']:,} | {t['duplicate_rows_removed']:,} | "
            f"{t['corrected_rows']:,} | `{t['reconciled']}` |"
        )
    lines.append(
        f"| **Total** | **{totals['source_rows_total']:,}** | **{totals['accepted_rows_total']:,}** | "
        f"**{totals['rejected_rows_total']:,}** | **{totals['duplicate_rows_removed']:,}** | "
        f"**{totals['corrected_rows_total']:,}** | **`{summary['all_reconciled']}`** |"
    )
    lines.append("")

    # Audit reasons breakdown
    lines.extend(["## Audit Event Breakdown (Aggregate)", "", "| Table | Disposition | Reason Code | Count |", "|---|---|---|---:|"])
    for table_name in ("patients", "conditions", "medications", "observations"):
        t = summary["tables"].get(table_name, {})
        for ev in t.get("audit_reason_counts", []):
            lines.append(f"| `{table_name}` | `{ev['disposition']}` | `{ev['reason_code']}` | {ev['count']:,} |")
    lines.append("")

    # Medication normalization coverage
    med_cov = summary.get("medication_normalization", {})
    lines.extend(
        [
            "## Medication Terminology Coverage",
            "",
            f"- **Row coverage (mapped + ingredient match):** `{med_cov.get('row_coverage_pct', 0)}%` ({med_cov.get('mapped_rows', 0):,} mapped, {med_cov.get('ingredient_match_rows', 0):,} ingredient-matched, {med_cov.get('unmapped_rows', 0):,} unmapped)",
            f"- **Code coverage:** `{med_cov.get('code_coverage_pct', 0)}%` ({med_cov.get('distinct_mapped_codes', 0)} mapped vs {med_cov.get('distinct_unmapped_codes', 0)} unmapped)",
            f"- **Metformin rows:** {med_cov.get('metformin_rows', 0):,} (combination products: {med_cov.get('metformin_combination_rows', 0):,})",
            "",
        ]
    )

    # Lab normalization summary
    lab = summary.get("laboratory_normalization", {})
    lines.extend(
        [
            "## Laboratory Unit Conversions & Quarantines",
            "",
            f"- **Total unit conversions:** {lab.get('total_unit_conversions', 0):,}",
            f"- **Total quarantined unit rows:** {lab.get('total_quarantined_units', 0):,}",
            f"- **Literal `'null'` unit sentinels normalized:** {lab.get('total_sentinel_null_units', 0):,}",
            f"- **Text observation values redacted:** {lab.get('total_redacted_text_observations', 0):,}",
            f"- **HbA1c values flagged `< 4.0%` (preserved unclipped):** {lab.get('hba1c_below_typical_range_flagged_count', 0):,}",
            "",
        ]
    )
    if lab.get("unit_conversions"):
        lines.extend(["| Code | From | To | Count |", "|---|---|---|---:|"])
        for c in lab["unit_conversions"]:
            lines.append(f"| `{c['code']}` | `{c['from_unit']}` | `{c['to_unit']}` | {c['row_count']:,} |")
        lines.append("")
    if lab.get("quarantined_units"):
        lines.extend(["| Code | Unit | Reason Code | Count |", "|---|---|---|---:|"])
        for q in lab["quarantined_units"]:
            lines.append(f"| `{q['code']}` | `{q['unit']}` | `{q['reason_code']}` | {q['row_count']:,} |")
        lines.append("")

    # Integrity & privacy validation
    lines.extend(
        [
            "## Integrity & Privacy Validation",
            "",
            f"- **SQLite `integrity_check`:** `{summary['integrity']['integrity_check']}`",
            f"- **Foreign key violations:** `{summary['integrity']['foreign_key_violations']}`",
            f"- **Raw patient UUIDs found in warehouse:** `{summary['privacy']['raw_patient_uuids_found_in_warehouse']}`",
            f"- **Excluded identifier columns present:** `{summary['privacy']['direct_identifier_columns_present']}`",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def save_etl_reports(summary: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Validate privacy guardrails and write aggregate JSON and Markdown ETL reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(summary, indent=2)
    md_text = render_etl_markdown(summary)

    assert_privacy_safe_report(json_text)
    assert_privacy_safe_report(md_text)

    json_path = output_dir / "etl_summary.json"
    md_path = output_dir / "etl_summary.md"
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path
