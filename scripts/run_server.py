"""CLI launcher for the local loopback CohortIQ Phase 3 REST API server."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cohortiq.api.security import LOOPBACK_HOSTS  # noqa: E402
from cohortiq.api.server import CohortIQHTTPServer  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start the local CohortIQ privacy-preserving research REST API server."
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=PROJECT_ROOT / "data" / "processed" / "cohortiq.db",
        help="Path to the published SQLite warehouse database.",
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        default=PROJECT_ROOT / "reports",
        help="Directory containing privacy-safe aggregate reports.",
    )
    parser.add_argument(
        "--static-dir",
        type=Path,
        default=PROJECT_ROOT / "src" / "cohortiq" / "dashboard" / "static",
        help="Dedicated directory for explicitly approved static frontend assets.",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Loopback bind host (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port (default: 8000).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.host.strip().lower() not in LOOPBACK_HOSTS:
        print(
            "ERROR: Only loopback hosts (127.0.0.1, localhost, ::1) are permitted for this local demo server.",
            file=sys.stderr,
        )
        return 2
    if not (1 <= args.port <= 65535):
        print("ERROR: Port must be between 1 and 65535.", file=sys.stderr)
        return 2

    server = CohortIQHTTPServer(
        (args.host, args.port),
        db_path=args.db_path,
        reports_dir=args.reports_dir,
        static_dir=args.static_dir,
    )
    print(f"CohortIQ API listening on http://{args.host}:{args.port} (loopback only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down CohortIQ API server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
