"""CLI runner for CohortIQ Temporal Privacy Verification (date-shifting bonus)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cohortiq.privacy.temporal_shift import (  # noqa: E402
    DEFAULT_MAX_OFFSET_DAYS,
    InsufficientDiskSpaceError,
    NoValidOffsetError,
    run_temporal_privacy_verification,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run isolated deterministic patient date-shifting and verify preservation of "
            "the mandatory clinical research result."
        )
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "raw",
        help="Directory containing authorized raw CSV datasets.",
    )
    parser.add_argument(
        "--orig-db-path",
        type=Path,
        default=PROJECT_ROOT / "data" / "processed" / "cohortiq.db",
        help="Path to the existing verified SQLite warehouse (read-only; never modified).",
    )
    parser.add_argument(
        "--key-path",
        type=Path,
        default=None,
        help="Optional local HMAC key file path (COHORTIQ_HMAC_KEY env takes priority).",
    )
    parser.add_argument(
        "--temp-dir",
        type=Path,
        default=None,
        help="Optional parent directory for the isolated temporary workspace (auto-cleaned).",
    )
    parser.add_argument(
        "--max-offset-days",
        type=int,
        default=DEFAULT_MAX_OFFSET_DAYS,
        help=f"Symmetric bound for deterministic nonzero day offsets (default: {DEFAULT_MAX_OFFSET_DAYS}).",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=PROJECT_ROOT / "reports" / "temporal_privacy_verification.json",
        help="Output path for the privacy-safe aggregate verification JSON report.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_temporal_privacy_verification(
            raw_dir=args.raw_dir,
            orig_db_path=args.orig_db_path,
            key_path=args.key_path,
            temp_parent=args.temp_dir,
            output_json=args.output_json,
            max_offset_days=args.max_offset_days,
            progress_cb=lambda msg: print(msg, flush=True),
        )
    except (FileNotFoundError, ValueError, NoValidOffsetError, InsufficientDiskSpaceError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
