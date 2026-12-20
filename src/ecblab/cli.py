"""Command line entry point.

    ecblab ingest statements --from 1999 --to 2026
    ecblab ingest market --from 2004
    ecblab ingest all

Exit code is non-zero if anything failed, so a scheduler (cron, Databricks
Workflows, GitHub Actions) marks the run red instead of silently green.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from ecblab.http import PoliteClient
from ecblab.ingest.market import ingest_market
from ecblab.ingest.statements import IngestReport, ingest_statements
from ecblab.landing import LandingZone


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ecblab")
    parser.add_argument("--landing", type=Path, default=Path("data/landing"))
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="download raw data into the landing zone")
    ingest.add_argument("what", choices=["statements", "market", "all"])
    ingest.add_argument("--from", dest="start", type=int, default=1999)
    ingest.add_argument("--to", dest="end", type=int, default=date.today().year)
    ingest.add_argument("--force", action="store_true", help="re-download even if already landed")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    zone = LandingZone(args.landing)
    years = range(args.start, args.end + 1)
    reports: dict[str, IngestReport] = {}
    with PoliteClient() as client:
        if args.what in ("statements", "all"):
            reports["statements"] = ingest_statements(client, zone, years, force=args.force)
        if args.what in ("market", "all"):
            reports["market"] = ingest_market(client, zone, years, force=args.force)

    for name, report in reports.items():
        print(f"{name}: {report.summary()}")
        for key, err in report.failed.items():
            print(f"  FAILED {key}: {err}")
    return 1 if any(r.failed for r in reports.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
