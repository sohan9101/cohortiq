"""CLI runner for the CohortIQ Phase 2 Clinical Research Query Engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cohortiq.research.cohort import execute_cohort_query, explain_query_plan  # noqa: E402
from cohortiq.research.independent_verify import verify_mandatory_question  # noqa: E402
from cohortiq.research.models import CohortQuerySpec, QueryValidationError  # noqa: E402
from cohortiq.research.presets import get_preset, list_presets  # noqa: E402
from cohortiq.research.privacy_guard import assert_safe_research_output  # noqa: E402


def _load_custom_spec(query_json_arg: str) -> CohortQuerySpec:
    candidate = Path(query_json_arg)
    if candidate.is_file():
        raw_text = candidate.read_text(encoding="utf-8")
    else:
        raw_text = query_json_arg
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise QueryValidationError("Invalid JSON supplied for --query-json.") from exc
    return CohortQuerySpec.from_dict(parsed)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run privacy-preserving clinical cohort queries against CohortIQ SQLite warehouse."
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=PROJECT_ROOT / "data" / "processed" / "cohortiq.db",
        help="Path to the published SQLite warehouse database.",
    )
    parser.add_argument(
        "--list-presets",
        action="store_true",
        help="List all available research presets and exit.",
    )
    parser.add_argument(
        "--preset",
        type=str,
        default=None,
        help="Run a named research preset (e.g., mandatory, type2_diabetes, metformin_patients).",
    )
    parser.add_argument(
        "--query-json",
        type=str,
        default=None,
        help="Run a validated custom query from a JSON string or path to a JSON file.",
    )
    parser.add_argument(
        "--explain-plan",
        action="store_true",
        help="Include SQLite EXPLAIN QUERY PLAN output (no row data).",
    )
    parser.add_argument(
        "--verify-independent",
        action="store_true",
        help="Run independent raw-CSV verification against the SQL warehouse for the mandatory question.",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "raw",
        help="Directory containing raw CSV files for --verify-independent.",
    )
    parser.add_argument(
        "--key-path",
        type=Path,
        default=None,
        help="Optional local HMAC key file path for --verify-independent.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional output path to write the privacy-safe JSON result.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.list_presets:
        payload: dict[str, Any] = {"presets": list_presets()}
        assert_safe_research_output(payload)
        print(json.dumps(payload, indent=2))
        return 0

    if args.verify_independent:
        payload = verify_mandatory_question(
            db_path=args.db_path,
            raw_dir=args.raw_dir,
            key_path=args.key_path,
        )
    elif args.preset or args.query_json:
        if args.preset and args.query_json:
            print("ERROR: Specify either --preset or --query-json, not both.", file=sys.stderr)
            return 2
        try:
            spec = get_preset(args.preset) if args.preset else _load_custom_spec(args.query_json)
        except (KeyError, QueryValidationError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = execute_cohort_query(args.db_path, spec)
        if args.explain_plan:
            payload["query_plan"] = explain_query_plan(args.db_path, spec)
    else:
        print("ERROR: Provide --list-presets, --preset, --query-json, or --verify-independent.", file=sys.stderr)
        return 2

    assert_safe_research_output(payload)
    out_text = json.dumps(payload, indent=2)
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(out_text + "\n", encoding="utf-8")
    print(out_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
