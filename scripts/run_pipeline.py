"""CLI entry point to run the CohortIQ Phase 1 SQLite ETL pipeline."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cohortiq.etl.pipeline import run_etl_pipeline  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the privacy-protected CohortIQ SQLite clinical data warehouse."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "raw",
        help="Directory containing patients.csv, conditions.csv, medications.csv, observations.csv.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=PROJECT_ROOT / "data" / "processed" / "cohortiq.db",
        help="Target path for the published SQLite warehouse database.",
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        default=PROJECT_ROOT / "reports",
        help="Directory where privacy-safe aggregate JSON/Markdown reports are written.",
    )
    parser.add_argument(
        "--key-path",
        type=Path,
        default=None,
        help="Optional local HMAC key file path (overrides default; COHORTIQ_HMAC_KEY env takes priority).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = run_etl_pipeline(
        data_dir=args.data_dir,
        db_path=args.db_path,
        reports_dir=args.reports_dir,
        key_path=args.key_path,
        progress_cb=print,
    )
    totals = summary["totals"]
    perf = summary["performance"]
    print(
        f"ETL completed: source={totals['source_rows_total']:,} "
        f"accepted={totals['accepted_rows_total']:,} "
        f"rejected={totals['rejected_rows_total']:,} "
        f"duplicates={totals['duplicate_rows_removed']:,} "
        f"corrected={totals['corrected_rows_total']:,}"
    )
    print(
        f"Runtime={perf['elapsed_seconds']:.2f}s "
        f"PeakRSS={perf['peak_rss_mb']} MB "
        f"DB={perf['db_size_mb']} MB ({args.db_path})"
    )
    if "reports" in summary:
        print(f"JSON report: {summary['reports']['json_path']}")
        print(f"Markdown report: {summary['reports']['markdown_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
