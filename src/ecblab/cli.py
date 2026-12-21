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

    llm = sub.add_parser("llm", help="LLM labelling: evaluate on human-labelled ECB sentences")
    llm.add_argument("action", choices=["eval", "export", "label", "load"])
    llm.add_argument("--path", type=Path, default=Path("data/lake"), help="local Delta root")
    llm.add_argument("--changes", type=Path, default=None,
                     help="items file (default data/llm/changes.jsonl, or qa_items.jsonl with --source qa)")
    llm.add_argument("--source", choices=["changes", "qa"], default="changes",
                     help="statement changes (phase 6) or press-conference answers")
    llm.add_argument("--workers", type=int, default=3)
    llm.add_argument("--split", choices=["val", "test"], default="val")
    llm.add_argument("--model", default="claude-haiku-5-5")
    llm.add_argument("--effort", choices=["low", "medium", "high"], default="low")
    llm.add_argument("--ref", type=Path, default=Path("data/external/gtfintechlab_ecb"))
    llm.add_argument("--cache", type=Path, default=Path("data/llm/cache.jsonl"))
    llm.add_argument("--backend", choices=["subscription", "api"], default="subscription",
                     help="subscription: Claude Code CLI on a Claude plan (no key, no credits); api: Console credits")
    llm.add_argument("--config-dir", default="~/.claude-acct2", help="CLAUDE_CONFIG_DIR of the subscription account")

    serve = sub.add_parser("serve", help="phase 8: serving snapshot, API, MCP server, assistant")
    serve.add_argument("action", choices=["build", "api", "mcp", "ask", "eval"])
    serve.add_argument("question", nargs="?", help="for ask")
    serve.add_argument("--db", type=Path, default=Path("data/serve/ecblab.duckdb"))
    serve.add_argument("--path", type=Path, default=Path("data/lake"), help="local Delta root (build)")
    serve.add_argument("--study", type=Path, default=Path("docs/results/event_study.json"))
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--model", default="haiku", help="CLI model alias for ask/eval")
    serve.add_argument("--config-dir", default="~/.claude-acct2", help="CLAUDE_CONFIG_DIR of the subscription")
    serve.add_argument("--out", type=Path, default=Path("docs/results/ask_eval.jsonl"))

    hold = sub.add_parser("holdout", help="pre-registered 2026 holdout: freeze predictions, evaluate later")
    hold.add_argument("action", choices=["freeze", "eval"])
    hold.add_argument("--outcome", choices=["intraday", "daily"], default="intraday", help="for eval")
    hold.add_argument("--db", type=Path, default=Path("data/serve/ecblab.duckdb"))
    hold.add_argument("--frozen", type=Path, default=Path("docs/results/holdout_2026.json"))

    study = sub.add_parser("study", help="phase 7 event study on gold.meeting_reaction")
    study.add_argument("--path", type=Path, default=Path("data/lake"), help="local Delta root")
    study.add_argument("--catalog", help="Unity Catalog name (Databricks); replaces --path")
    study.add_argument("--out", type=Path, default=None, help="default docs/results/event_study.json (qa_study.json with --qa)")
    study.add_argument("--qa", action="store_true", help="pre-registered press-conference Q&A test (note 11)")
    study.add_argument("--maturity", action="store_true", help="pre-registered long-maturity test (note 12)")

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
    if args.command == "llm":
        return _llm(args)
    if args.command == "study":
        return _study(args)
    if args.command == "serve":
        return _serve(args)
    if args.command == "holdout":
        return _holdout(args)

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


def _make_lake(args: argparse.Namespace):
    """Local Delta (--path) or Unity Catalog (--catalog); the landing root may be a UC volume."""
    from ecblab.lake.core import Lake, get_spark

    landing = str(args.landing) if str(args.landing).startswith("/Volumes/") else str(args.landing.resolve())
    if getattr(args, "catalog", None):
        return Lake(get_spark(), landing_root=landing, catalog=args.catalog)
    return Lake(get_spark(), landing_root=landing, base_path=str(args.path.resolve()))


def _lake(args: argparse.Namespace) -> int:
    # Imported here: ingestion must not need Spark installed.
    from ecblab.gold.runner import build_gold
    from ecblab.lake.bronze import build_bronze
    from ecblab.lake.silver import build_silver
    from ecblab.quality.engine import run_contracts

    lake = _make_lake(args)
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


def _llm(args: argparse.Namespace) -> int:
    import json as _json

    from ecblab.llm import evaluate as ev
    from ecblab.llm.label import Cache, SubscriptionClient, Usage, label_sync

    if args.backend == "api":
        import anthropic

        client = anthropic.Anthropic()
    else:
        client = SubscriptionClient(args.config_dir)

    if args.action != "eval":
        return _llm_run(args, client)

    ev.download(args.ref)
    rows = ev.load(args.ref, args.split)
    usage = Usage()
    out = label_sync(client, [it for it, _ in rows], args.model, args.effort, Cache(args.cache), usage)
    gold = [g for _, g in rows]
    pred = [out[it.id]["after_stance"] for it, _ in rows]
    m4, m3 = ev.metrics(gold, pred), ev.metrics(ev.three_class(gold), ev.three_class(pred), ("hawkish", "dovish", "neutral"))
    report = {"split": args.split, "model": args.model, "effort": args.effort, "n": m4["n"],
              "accuracy_4": round(m4["accuracy"], 3), "macro_f1_4": round(m4["macro_f1"], 3),
              "accuracy_3": round(m3["accuracy"], 3), "macro_f1_3": round(m3["macro_f1"], 3),
              "kappa_3": round(m3["kappa"], 3), "f1_3": {k: round(v, 3) for k, v in m3["f1"].items()},
              "confusion_3": m3["confusion"], "requests": usage.requests, "cached": usage.cached_requests,
              "tokens_in": usage.input_tokens, "tokens_out": usage.output_tokens, "backend": args.backend,
              "api_equiv_cost_usd": round(usage.cost(), 4)}
    print(_json.dumps(report, indent=2))
    path = Path("docs/results/llm_eval.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(_json.dumps(report) + "\n")
    return 0


def _llm_run(args: argparse.Namespace, client) -> int:
    import json as _json

    from ecblab.llm import run
    from ecblab.llm.label import Cache

    def lake():
        from ecblab.lake.core import Lake, get_spark

        return Lake(get_spark(), landing_root=str(args.landing.resolve()), base_path=str(args.path.resolve()))

    qa = args.source == "qa"
    items_path = args.changes or Path("data/llm/qa_items.jsonl" if qa else "data/llm/changes.jsonl")
    cache_path = Path("data/llm/cache_qa.jsonl") if qa and args.cache == Path("data/llm/cache.jsonl") else args.cache
    cache = Cache(cache_path)
    if args.action == "export":
        n = (run.export_qa if qa else run.export)(lake(), items_path)
        print(f"{n} items -> {items_path}")
    elif args.action == "label":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
        report = run.label_all(client, run.load_items(items_path), args.model, args.effort, cache, args.workers)
        print(_json.dumps(report, indent=2))
    elif qa:
        rows = run.collect_qa(run.load_items(items_path), args.model, args.effort, cache)
        print(f"{run.load_qa(lake(), rows)} rows -> silver.qa_label")
    else:
        rows = run.collect(run.load_items(items_path), args.model, args.effort, cache)
        print(f"{run.load(lake(), rows)} rows -> silver.change_label")
    return 0


def _serve(args: argparse.Namespace) -> int:
    import json as _json

    if args.action == "build":
        from ecblab.lake.core import Lake, get_spark
        from ecblab.serve.snapshot import build

        lake = Lake(get_spark(), landing_root=str(args.landing.resolve()), base_path=str(args.path.resolve()))
        print(f"snapshot {args.db}: {build(lake, args.db, args.study)}")
        return 0
    if args.action == "api":
        import uvicorn

        from ecblab.serve.api import create_app

        uvicorn.run(create_app(args.db), host="127.0.0.1", port=args.port)
        return 0
    if args.action == "mcp":
        from ecblab.serve.mcp_server import create_server

        create_server(args.db).run("stdio")
        return 0

    from ecblab.llm.run import usage_ok
    from ecblab.serve.ask import ask

    if args.action == "ask":
        if not args.question:
            raise SystemExit("ask needs a question")
        a = ask(args.question, args.db, args.model, args.config_dir)
        print(a.text)
        print("\n-- tools: " + ", ".join(f"{c['tool']}({_json.dumps(c['input'])})" for c in a.tool_calls))
        return 0

    from datetime import datetime as _dt

    from ecblab.serve.ask_eval import cases, check
    from ecblab.serve.store import Store

    rows, passed = [], 0
    for case in cases(Store(args.db)):
        ok_to_go, wait = usage_ok()
        if not ok_to_go:
            print("weekly limit reached: stopping")
            break
        if wait:
            import time

            time.sleep(wait)
        try:
            a = ask(case.question, args.db, args.model, args.config_dir)
            ok, text, calls, cost = check(case, a.text), a.text, a.tool_calls, a.cost_usd
        except Exception as e:  # noqa: BLE001 - a failed case is a failed case
            ok, text, calls, cost = False, f"ERROR: {e}", [], 0.0
        passed += ok
        rows.append({"id": case.id, "ok": ok, "expect": case.expect, "answer": text,
                     "tools": [c["tool"] for c in calls], "cost_usd": round(cost, 5)})
        print(f"{'PASS' if ok else 'FAIL'}  {case.id:<16} tools={len(calls)}  {text[:90]!r}")
    summary = {"run_at": _dt.now().isoformat(timespec="seconds"), "model": args.model,
               "passed": passed, "n": len(rows), "cost_usd": round(sum(r["cost_usd"] for r in rows), 4), "cases": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a") as f:
        f.write(_json.dumps(summary) + "\n")
    print(f"{passed}/{len(rows)} passed, API-equivalent cost ${summary['cost_usd']}")
    return 0


def _holdout(args: argparse.Namespace) -> int:
    import json as _json

    from ecblab.analysis import holdout
    from ecblab.serve.store import Store

    st = Store(args.db)
    q = lambda sql: st.con.cursor().execute(sql).df()  # noqa: E731
    reaction, stance, changes = q("SELECT * FROM reaction"), q("SELECT * FROM stance"), q("SELECT * FROM changes")
    if args.action == "freeze":
        if args.frozen.exists():
            raise SystemExit(f"{args.frozen} exists: a holdout is frozen once. Delete it only to discard the test.")
        res = holdout.freeze(reaction, stance, changes, st.meta()["built_at"])
        args.frozen.write_text(_json.dumps(res, indent=2) + "\n")
        print(f"froze {len(res['meetings'])} meetings -> {args.frozen}; commit and push it before evaluating")
        return 0
    res = holdout.evaluate(_json.loads(args.frozen.read_text()), reaction, stance, changes, args.outcome)
    out = args.frozen.with_name(f"holdout_2026_eval_{args.outcome}.json")
    out.write_text(_json.dumps(res, indent=2) + "\n")
    print(_json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=2))
    return 0


def _study(args: argparse.Namespace) -> int:
    import json as _json

    df = _make_lake(args).read("gold", "meeting_reaction").toPandas()
    if args.maturity:
        from ecblab.analysis.maturity_study import run as run_mat

        res = run_mat(df)
        out = args.out or Path("docs/results/maturity_study.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_json.dumps(res, indent=2) + "\n")
        for f in res["confirmatory"]:
            print(f"{f['name']:<34} coef {f['coef']:>8.3f}  p {f['p']:.4f}  n {f['n']:>3}  "
                  f"OOS R2 {f['oos']['oos_r2_vs_base']:>7.4f}  -> {f['decision']}")
        print("secondary:")
        for f in res["secondary"]:
            print(f"  {f['name']:<34} coef {f['coef']:>8.3f}  p {f['p']:.4f}  n {f['n']}")
        return 0
    if args.qa:
        from ecblab.analysis.qa_study import run as run_qa

        res = run_qa(df)
        out = args.out or Path("docs/results/qa_study.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_json.dumps(res, indent=2) + "\n")
        for f in [res["h3"], res["h3b"], *res["robustness"]]:
            print(f"{f['name']:<36} coef {f['coef']:>8.3f}  t {f['t']:>6.2f}  p {f['p']:.3f}  n {f['n']}")
        print(_json.dumps(res["oos"], indent=2))
        print("decision (pre-registered rule):", res["decision"])
        return 0

    from ecblab.analysis.event_study import run

    res = run(df)
    out = args.out or Path("docs/results/event_study.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_json.dumps(res, indent=2) + "\n")
    for key in ("h1", "h2", "robustness", "exploratory"):
        for f in res[key]:
            print(f"{f['name']:<44} coef {f['coef']:>8.3f}  t {f['t']:>6.2f}  p {f['p']:.3f}  n {f['n']}")
    print(_json.dumps(res["oos"], indent=2))
    return 0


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
