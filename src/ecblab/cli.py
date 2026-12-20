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
from ecblab.ingest.eampd import ingest_eampd
from ecblab.ingest.market import ingest_market
from ecblab.ingest.statements import IngestReport, ingest_statements
from ecblab.landing import LandingZone


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ecblab")
    parser.add_argument("--landing", type=Path, default=Path("data/landing"))
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="download raw data into the landing zone")
    ingest.add_argument("what", choices=["statements", "market", "eampd", "all"])
    ingest.add_argument("--from", dest="start", type=int, default=1999)
    ingest.add_argument("--to", dest="end", type=int, default=date.today().year)
    ingest.add_argument("--force", action="store_true", help="re-download even if already landed")

    lake = sub.add_parser("lake", help="build Delta tables and run data contracts")
    lake.add_argument("action", choices=["build", "check"], help="check: run the contracts only")
    lake.add_argument("--show-passed", action="store_true", help="list passing checks too")
    lake.add_argument("--layer", choices=["bronze", "silver", "gold", "all"], default="all")
    lake.add_argument("--path", type=Path, default=Path("data/lake"), help="local Delta root")
    lake.add_argument("--catalog", help="Unity Catalog name (Databricks); replaces --path")

    dbx = sub.add_parser("dbx", help="Databricks: login check, setup, upload, run")
    dbx.add_argument("action", choices=["whoami", "setup", "upload", "run"])
    dbx.add_argument("--host", help="workspace URL (default: $DATABRICKS_HOST)")
    dbx.add_argument("--catalog", default="ecblab")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.command == "lake":
        return _lake(args)
    if args.command == "dbx":
        return _dbx(args)

    zone = LandingZone(args.landing)
    years = range(args.start, args.end + 1)
    reports: dict[str, IngestReport] = {}
    with PoliteClient() as client:
        if args.what in ("statements", "all"):
            reports["statements"] = ingest_statements(client, zone, years, force=args.force)
        if args.what in ("market", "all"):
            reports["market"] = ingest_market(client, zone, years, force=args.force)
        if args.what in ("eampd", "all"):
            reports["eampd"] = ingest_eampd(client, zone, force=args.force)

    for name, report in reports.items():
        print(f"{name}: {report.summary()}")
        for key, err in report.failed.items():
            print(f"  FAILED {key}: {err}")
    return 1 if any(r.failed for r in reports.values()) else 0


def _lake(args: argparse.Namespace) -> int:
    # Imported here: ingestion must not need Spark installed.
    from ecblab.gold.runner import build_gold
    from ecblab.lake.bronze import build_bronze
    from ecblab.lake.core import Lake, get_spark
    from ecblab.lake.silver import build_silver
    from ecblab.quality.engine import run_contracts

    landing = str(args.landing) if str(args.landing).startswith("/Volumes/") else str(args.landing.resolve())
    if args.catalog:
        lake = Lake(get_spark(), landing_root=landing, catalog=args.catalog)
    else:
        lake = Lake(get_spark(), landing_root=landing, base_path=str(args.path.resolve()))
    layers = ["bronze", "silver", "gold"] if args.layer == "all" else [args.layer]

    if args.action == "build":
        builders = {"bronze": build_bronze, "silver": build_silver, "gold": build_gold}
        for layer in layers:
            print(f"{layer}:", builders[layer](lake))

    results = run_contracts(lake, layers)
    for r in results:
        if not r.passed or args.show_passed:
            print(f"  [{r.label}] {r.table}: {r.check}: {r.detail}")
    n_fail = sum(r.blocking for r in results)
    n_warn = sum(not r.passed and not r.blocking for r in results)
    print(f"quality: {len(results)} checks, {len(results) - n_fail - n_warn} passed, {n_warn} warnings, {n_fail} failures")
    return 1 if n_fail else 0


def _dbx(args: argparse.Namespace) -> int:
    from ecblab.platform import dbx

    w = dbx.client(args.host)
    if args.action == "whoami":
        print(w.current_user.me().user_name)
    elif args.action == "setup":
        print("created:", dbx.setup(w, args.catalog) or "nothing (all present)")
    elif args.action == "upload":
        print(dbx.upload(w, args.catalog, args.landing.resolve()))
    elif args.action == "run":
        run = dbx.run_build(w, args.catalog, Path(__file__).resolve().parents[2])
        print(dbx.describe(run))
        print(dbx.run_output(w, run)[-4000:])
        return 0 if run.state and run.state.result_state and run.state.result_state.value == "SUCCESS" else 1
    return 0


def run() -> None:
    """Console-script / Databricks wheel entry point.

    Databricks calls the entry point and ignores its return value, so a failed
    check would show as a green run. Exit non-zero explicitly instead.
    """
    code = main()
    if code:
        sys.exit(code)


if __name__ == "__main__":
    run()
