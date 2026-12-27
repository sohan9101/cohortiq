"""Memory-efficient, privacy-safe CSV data profiler powered by Python 3.11 and SQLite.

Rules enforced by this module:
- Never emit raw patient records, names, addresses, IDs, or exact individual dates.
- Stream rows losslessly via `cohortiq.profiler_stdlib` without loading large CSVs
  into memory, using temporary on-disk SQLite indexing for exact duplicate counts.
- Refuse to export a JSON/Markdown report if a UUID-like identifier pattern is detected.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import json
import re
import sys
from pathlib import Path
from typing import Any

from cohortiq.config import DEFAULT_DATA_DIR, DEFAULT_REPORTS_DIR
from cohortiq.profiler_stdlib import profile_datasets_stdlib

UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


def _get_process_memory_mb() -> dict[str, float | None]:
    """Return current and peak RSS in MB without extra dependencies."""
    if sys.platform == "win32":
        try:
            class _ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.wintypes.DWORD),
                    ("PageFaultCount", ctypes.wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.wintypes.HANDLE,
                ctypes.POINTER(_ProcessMemoryCounters),
                ctypes.wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                mib = 1024 * 1024
                return {
                    "current_rss_mb": round(counters.WorkingSetSize / mib, 2),
                    "peak_rss_mb": round(counters.PeakWorkingSetSize / mib, 2),
                }
        except Exception:
            pass
        return {"current_rss_mb": None, "peak_rss_mb": None}

    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF)
        peak_mb = usage.ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
        return {"current_rss_mb": None, "peak_rss_mb": round(peak_mb, 2)}
    except Exception:
        return {"current_rss_mb": None, "peak_rss_mb": None}


def _assert_no_uuid_leak(payload_text: str) -> None:
    """Fail fast if a serialized aggregate report accidentally contains a UUID."""
    if UUID_PATTERN.search(payload_text):
        raise RuntimeError(
            "Privacy guard triggered: UUID-like identifier detected in profiling report. "
            "Aborting export."
        )


def profile_datasets(data_dir: Path) -> dict[str, Any]:
    """Profile all expected CohortIQ CSV files using the streaming stdlib + SQLite engine."""
    return profile_datasets_stdlib(data_dir=data_dir, memory_getter=_get_process_memory_mb)


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a concise, human-readable, privacy-safe Markdown profiling report."""
    lines: list[str] = [
        "# CohortIQ — Aggregate Data Profiling Report",
        "",
        f"- **Generated (UTC):** `{report['metadata']['generated_at_utc']}`",
        f"- **Profiling engine:** `{report['metadata'].get('engine', 'stdlib_streaming')}`",
        f"- **Python version:** `{report['metadata']['python_version']}`",
        f"- **SQLite version:** `{report['metadata'].get('sqlite_version')}`",
        f"- **Total runtime:** `{report['performance']['total_elapsed_seconds']} s`",
        f"- **Peak process RSS:** `{report['performance']['process_memory_final_mb'].get('peak_rss_mb')} MB`",
        "",
        "> Privacy notice: This report contains aggregate counts, schemas, format masks, and clinical terminology only. No raw patient rows, names, addresses, identifiers, or individual dates are included.",
        "",
    ]

    if report["missing_files"]:
        lines.extend(
            [
                "## Missing Datasets",
                "",
                *[f"- `{f}`" for f in report["missing_files"]],
                "",
            ]
        )

    lines.extend(
        [
            "## Row Counts and File Sizes",
            "",
            "| Dataset | File | Size (MB) | Expected | Actual | Diff | Exact Duplicates | Runtime (s) |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for name, ds in report["datasets"].items():
        if ds["status"] != "OK":
            lines.append(
                f"| `{name}` | `{ds['filename']}` | - | {ds['expected_rows']:,} | MISSING | - | - | - |"
            )
            continue
        lines.append(
            f"| `{name}` | `{ds['filename']}` | {ds['file_size_mb']:.2f} | "
            f"{ds['expected_rows']:,} | {ds['actual_rows']:,} | {ds['row_count_diff']:+,} | "
            f"{ds['duplicates']['extra_duplicate_rows']:,} | {ds['elapsed_seconds']:.2f} |"
        )
    lines.append("")

    if report["referential_integrity"]:
        lines.extend(
            [
                "## Patient Referential Integrity",
                "",
                "| Dataset | FK Column | Total Rows | Missing FK | Matched | Orphan Rows | Distinct FK Patients | Distinct Orphan Patients |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for name, ri in report["referential_integrity"].items():
            if not ri.get("checked"):
                continue
            lines.append(
                f"| `{name}` | `{ri['fk_column']}` | {ri['total_rows']:,} | {ri['missing_fk_rows']:,} | "
                f"{ri['matched_rows']:,} | {ri['orphan_rows']:,} | {ri['distinct_fk_patients']:,} | "
                f"{ri['distinct_orphan_patients']:,} |"
            )
        lines.append("")

    for name, ds in report["datasets"].items():
        if ds["status"] != "OK":
            continue
        inferred_map = {
            c["name"]: c["inferred_type"] for c in ds["inferred_schema"]["columns"]
        }
        lines.extend(
            [
                f"## Dataset: `{name}` (`{ds['filename']}`)",
                "",
                "| Column | Inferred Type | Missing | Missing % | Distinct | Padded WS | Sentinel Strings |",
                "|---|---|---:|---:|---:|---:|---:|",
            ]
        )
        for col in ds["column_quality"]:
            lines.append(
                f"| `{col['column']}` | `{inferred_map.get(col['column'], 'VARCHAR')}` | "
                f"{col['missing_count']:,} | {col['missing_pct']:.2f}% | "
                f"{col['distinct_non_null_count']:,} | {col['leading_or_trailing_ws_count']:,} | "
                f"{col['sentinel_string_count']:,} |"
            )
        lines.append("")

        if ds.get("patient_identifier_check"):
            pic = ds["patient_identifier_check"]
            lines.extend(
                [
                    f"- **Patient ID check (`{pic.get('column')}`):** unique PK = `{pic.get('is_unique_primary_key')}`, "
                    f"missing = `{pic.get('missing_id_count')}`, duplicate values = `{pic.get('duplicate_id_value_count')}`, "
                    f"UUID-formatted = `{pic.get('uuid_format_count'):,}`, non-UUID = `{pic.get('non_uuid_format_count'):,}`",
                    "",
                ]
            )

        if ds.get("date_profiles"):
            lines.extend(
                [
                    "### Date / Timestamp Formats",
                    "",
                    "| Column | Non-Missing | ISO Date | ISO DT (Z) | ISO DT (Offset) | ISO DT (Naive) | Other | Invalid | Year Range |",
                    "|---|---:|---:|---:|---:|---:|---:|---:|---|",
                ]
            )
            for dcol, dp in ds["date_profiles"].items():
                if dcol == "_chronology":
                    continue
                yr = (
                    f"{dp['min_year']}–{dp['max_year']}"
                    if dp["min_year"] is not None
                    else "-"
                )
                lines.append(
                    f"| `{dcol}` | {dp['non_missing_count']:,} | {dp['iso_date_count']:,} | "
                    f"{dp['iso_datetime_utc_z_count']:,} | {dp['iso_datetime_offset_count']:,} | "
                    f"{dp['iso_datetime_naive_count']:,} | {dp['other_format_count']:,} | "
                    f"{dp['invalid_date_count']:,} | {yr} |"
                )
            lines.append("")
            if "_chronology" in ds["date_profiles"]:
                ch = ds["date_profiles"]["_chronology"]
                lines.extend(
                    [
                        f"- **Chronology check:** `STOP < START` (calendar date) = `{ch['stop_before_start_calendar_date_count']:,}`, "
                        f"`STOP < START` (timestamp) = `{ch['stop_before_start_timestamp_count']:,}`",
                        "",
                    ]
                )

    cf = report.get("clinical_findings", {})
    if "metformin" in cf and cf["metformin"].get("checked"):
        mf = cf["metformin"]
        lines.extend(
            [
                "## Clinical Finding: Metformin Medications",
                "",
                f"- **Total rows matching `%metformin%`:** {mf['total_metformin_rows']:,}",
                f"- **Distinct patients:** {mf['total_distinct_metformin_patients']:,}",
                f"- **Combination-product rows (`/` in description):** {mf['combination_product_row_count']:,}",
                f"- **Codes with >1 description across medications table:** {mf['codes_with_multiple_descriptions_in_table']:,}",
                "",
                "| RxNorm Code | Description | Rows | Distinct Patients | Missing START | Missing STOP | Combo |",
                "|---|---|---:|---:|---:|---:|---|",
            ]
        )
        for item in mf["metformin_code_descriptions"]:
            lines.append(
                f"| `{item['code']}` | {item['description']} | {item['row_count']:,} | "
                f"{item['distinct_patients']:,} | {item['missing_start_count']:,} | "
                f"{item['missing_stop_count']:,} | {'yes' if item['is_combination_product'] else 'no'} |"
            )
        lines.append("")

    if "diabetes_conditions" in cf and cf["diabetes_conditions"].get("checked"):
        dc = cf["diabetes_conditions"]
        lines.extend(
            [
                "## Clinical Finding: Diabetes Diagnoses",
                "",
                f"- **Target SNOMED `{dc['target_snomed_code']}` present:** `{dc['target_code_present']}`",
                f"- **Target code rows:** {dc['target_code_row_count']:,}",
                f"- **Target code distinct patients:** {dc['target_code_distinct_patients']:,}",
                "",
                "| System | Code | Description | Rows | Distinct Patients |",
                "|---|---|---|---:|---:|",
            ]
        )
        for item in dc["diabetes_related_codes"]:
            lines.append(
                f"| `{item['system']}` | `{item['code']}` | {item['description']} | "
                f"{item['row_count']:,} | {item['distinct_patients']:,} |"
            )
        lines.append("")

    if "observations_and_hba1c" in cf and cf["observations_and_hba1c"].get("checked"):
        oh = cf["observations_and_hba1c"]
        lines.extend(
            [
                "## Clinical Finding: HbA1c and Observation Units",
                "",
                f"- **Distinct observation codes:** {oh['distinct_observation_codes']:,}",
                f"- **Codes with multiple descriptions:** {oh['codes_with_multiple_descriptions']:,}",
                f"- **Codes with multiple units:** {oh['codes_with_multiple_units_count']:,}",
                f"- **HbA1c missing units:** {oh['hba1c_unit_whitespace_check']['missing_units_count']:,}",
                f"- **HbA1c padded-whitespace units:** {oh['hba1c_unit_whitespace_check']['padded_units_count']:,}",
                "",
                "| Code | Description | Units (Raw) | Type | Rows | Distinct Patients | Missing Val | Numeric Val | Non-Numeric | Min | Median | Max |",
                "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for g in oh["hba1c_groups"]:
            lines.append(
                f"| `{g['code']}` | {g['description']} | `{g['units_raw']}` | `{g['type']}` | "
                f"{g['row_count']:,} | {g['distinct_patients']:,} | {g['missing_value_count']:,} | "
                f"{g['numeric_value_count']:,} | {g['non_numeric_value_count']:,} | "
                f"{g['min_numeric']} | {g['median_numeric']} | {g['max_numeric']} |"
            )
        lines.append("")

        if oh["codes_with_multiple_units"]:
            lines.extend(
                [
                    "### Observation Codes With Multiple Unit Variants",
                    "",
                    "| Code | Descriptions | Units (row count) |",
                    "|---|---|---|",
                ]
            )
            for item in oh["codes_with_multiple_units"]:
                units_str = ", ".join(
                    f"`{u['unit_raw']}` ({u['row_count']:,})" for u in item["units"]
                )
                desc_str = "; ".join(item["descriptions"])
                lines.append(f"| `{item['code']}` | {desc_str} | {units_str} |")
            lines.append("")

    return "\n".join(lines) + "\n"


def save_report(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Validate privacy guardrails and write aggregate JSON and Markdown reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(report, indent=2)
    md_text = render_markdown_report(report)

    _assert_no_uuid_leak(json_text)
    _assert_no_uuid_leak(md_text)

    json_path = output_dir / "data_profile.json"
    md_path = output_dir / "data_profile.md"
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run privacy-safe aggregate profiling on CohortIQ raw CSV datasets."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Directory containing raw CSV files (default: {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_REPORTS_DIR,
        help=f"Directory for aggregate profiling outputs (default: {DEFAULT_REPORTS_DIR})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.data_dir.exists():
        print(f"ERROR: Data directory does not exist: {args.data_dir}", file=sys.stderr)
        return 2

    report = profile_datasets(data_dir=args.data_dir)
    json_path, md_path = save_report(report, args.output_dir)

    print(f"Profiling completed in {report['performance']['total_elapsed_seconds']:.2f}s")
    print(f"Peak process RSS: {report['performance']['process_memory_final_mb'].get('peak_rss_mb')} MB")
    print(f"JSON report: {json_path}")
    print(f"Markdown report: {md_path}")
    if report["missing_files"]:
        print(f"WARNING: Missing files: {', '.join(report['missing_files'])}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
