"""Data contracts: expectations as data, results as a table.

Each table has a contract in `contracts/<layer>.<table>.toml` that states
- its schema (column -> type, nullable), which downstream code relies on, and
- checks, each with a severity: `error` fails the build, `warn` is reported
  and stored but lets the build through.

Why declarative? A reviewer reads one file per table and knows what the table
promises; adding a check is a line of config, not code; and the same engine
runs the same contracts locally and on Databricks.

Every run appends its results to `ops.dq_results`. That history is what makes
"volume" checks possible (compare row counts with the last run) and what you
would put a dashboard or an alert on.
"""
from __future__ import annotations

import logging
import re
import tomllib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import resources
from typing import Any

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from ecblab.gold.runner import render
from ecblab.lake.core import Lake

log = logging.getLogger(__name__)

THIS_RE = re.compile(r"\{\{\s*this\s*\}\}")
RESULTS = ("ops", "dq_results")
SEVERITIES = ("error", "warn")
KINDS = ("unique", "fail_when", "accepted_values", "range", "references", "sql", "row_count", "freshness")


@dataclass(frozen=True)
class Result:
    table: str
    check: str
    kind: str
    severity: str
    passed: bool
    failed_rows: int
    detail: str

    @property
    def blocking(self) -> bool:
        return not self.passed and self.severity == "error"

    @property
    def label(self) -> str:
        return "PASS" if self.passed else ("FAIL" if self.severity == "error" else "WARN")


@dataclass(frozen=True)
class Contract:
    table: str  # "layer.table"
    description: str
    columns: dict[str, dict[str, Any]]
    checks: list[dict[str, Any]]
    volume: dict[str, Any] = field(default_factory=dict)

    @property
    def layer(self) -> str:
        return self.table.split(".")[0]

    @property
    def name(self) -> str:
        return self.table.split(".")[1]

    @classmethod
    def parse(cls, text: str) -> Contract:
        d = tomllib.loads(text)
        c = cls(d["table"], d.get("description", ""), d.get("columns", {}), d.get("checks", []), d.get("volume", {}))
        c.validate()
        return c

    def validate(self) -> None:
        """Fail on a malformed contract at load time, not halfway through a run."""
        for chk in self.checks:
            kinds = [k for k in KINDS if k in chk]
            if len(kinds) != 1:
                raise ValueError(f"{self.table}: check {chk.get('name')!r} needs exactly one of {KINDS}, got {kinds}")
            if chk.get("severity", "error") not in SEVERITIES:
                raise ValueError(f"{self.table}: check {chk.get('name')!r} has unknown severity")
            if "name" not in chk:
                raise ValueError(f"{self.table}: every check needs a name")
            if "allow" in chk and ("fail_when" not in chk or not chk.get("allow_reason")):
                raise ValueError(f"{self.table}: {chk['name']!r}: 'allow' needs fail_when and an allow_reason")


def load_contracts() -> dict[str, Contract]:
    folder = resources.files("ecblab.quality") / "contracts"
    contracts = [Contract.parse(f.read_text()) for f in folder.iterdir() if f.name.endswith(".toml")]
    return {c.table: c for c in sorted(contracts, key=lambda c: c.table)}


# ---------- individual checks ----------

def _sample(df: DataFrame, cols: list[str], n: int = 3) -> list[tuple]:
    return [tuple(r) for r in df.select(*cols).limit(n).collect()]


def _rows_result(c: Contract, chk: dict, kind: str, bad: DataFrame, show: list[str]) -> Result:
    n = bad.count()
    detail = "ok" if n == 0 else f"{n} rows, e.g. {_sample(bad, show)}"
    return Result(c.table, chk["name"], kind, chk.get("severity", "error"), n == 0, n, detail)


def check_schema(c: Contract, df: DataFrame) -> list[Result]:
    """Missing columns and type changes break consumers (error); new columns do not (warn)."""
    actual = {f.name: f.dataType.simpleString() for f in df.schema}
    problems, extra = [], sorted(actual.keys() - c.columns.keys())
    for col, spec in c.columns.items():
        want = spec["type"]
        got = actual.get(col)
        if got is None:
            problems.append(f"missing {col}")
        elif not (got == want or got.startswith(want + "<")):  # "array" matches array<...>
            problems.append(f"{col} is {got}, contract says {want}")
    out = [Result(c.table, "schema matches contract", "schema", "error", not problems, len(problems),
                  "; ".join(problems) or "ok")]
    if extra:
        out.append(Result(c.table, "no undeclared columns", "schema", "warn", False, len(extra),
                          f"not in contract: {extra}"))

    required = [col for col, spec in c.columns.items() if not spec.get("nullable", True) and col in actual]
    if required:
        row = df.select([F.sum(F.col(f"`{col}`").isNull().cast("int")).alias(col) for col in required]).first()
        bad = {col: row[col] for col in required if row and row[col]}
        out.append(Result(c.table, "required columns are not null", "not_null", "error", not bad,
                          sum(bad.values()), f"nulls: {bad}" if bad else "ok"))
    return out


def run_check(lake: Lake, c: Contract, df: DataFrame, chk: dict, today: datetime) -> Result:
    kind = next(k for k in KINDS if k in chk)
    spec = chk[kind]
    sev = chk.get("severity", "error")
    show = chk.get("show")

    if kind == "unique":
        dupes = df.groupBy(*spec).count().filter("count > 1")
        return _rows_result(c, chk, kind, dupes, spec)

    if kind == "fail_when":
        bad = df.filter(spec)
        if "allow" in chk:  # documented exceptions: known, explained, not failures
            bad = bad.filter(f"NOT ({chk['allow']})")
        return _rows_result(c, chk, kind, bad, show or df.columns[:3])

    if kind == "accepted_values":
        col, values = spec["column"], spec["values"]
        bad = df.filter(F.col(col).isNotNull() & ~F.col(col).isin(values))
        return _rows_result(c, chk, kind, bad.groupBy(col).count(), [col, "count"])

    if kind == "range":
        col = spec["column"]
        cond = F.lit(False)
        if "min" in spec:
            cond = cond | (F.col(col) < spec["min"])
        if "max" in spec:
            cond = cond | (F.col(col) > spec["max"])
        bad = df.filter(spec["where"]) if "where" in spec else df
        return _rows_result(c, chk, kind, bad.filter(cond), show or [col])

    if kind == "references":
        layer, table = spec["to"].split(".")
        key = spec.get("key", spec["column"])
        parent = lake.read(layer, table).select(F.col(key).alias(spec["column"]))
        orphans = df.select(spec["column"]).distinct().join(parent, spec["column"], "left_anti")
        return _rows_result(c, chk, kind, orphans, [spec["column"]])

    if kind == "sql":
        sql = THIS_RE.sub(lake.sql_ref(c.layer, c.name), spec)
        bad = lake.spark.sql(render(sql, lake))
        return _rows_result(c, chk, kind, bad, bad.columns[:4])

    if kind == "row_count":
        n = df.count()
        ok = spec.get("min", 0) <= n <= spec.get("max", float("inf"))
        return Result(c.table, chk["name"], kind, sev, ok, 0 if ok else 1, f"{n} rows")

    if kind == "freshness":
        col, max_age = spec["column"], spec["max_age_days"]
        group = spec.get("group_by")
        latest = (df.groupBy(group) if group else df).agg(F.max(col).alias("latest"))
        stale = latest.filter(F.datediff(F.lit(today.date()), F.col("latest")) > max_age)
        return _rows_result(c, chk, kind, stale, ([group] if group else []) + ["latest"])

    raise AssertionError(kind)


def check_volume(c: Contract, n: int, previous: int | None) -> Result | None:
    """Compare with the last recorded run: a sudden drop usually means a broken load."""
    if not c.volume or previous is None or previous == 0:
        return None
    change = (n - previous) / previous * 100
    max_drop, max_growth = c.volume.get("max_drop_pct", 100), c.volume.get("max_growth_pct", float("inf"))
    ok = -max_drop <= change <= max_growth
    return Result(c.table, "row count close to last run", "volume", c.volume.get("severity", "warn"), ok,
                  0 if ok else abs(n - previous), f"{previous} -> {n} ({change:+.1f}%)")


# ---------- running and storing ----------

def _previous_counts(lake: Lake) -> dict[str, int]:
    if not lake.exists(*RESULTS):
        return {}
    hist = lake.read(*RESULTS).select("run_at", "table", "row_count").distinct()
    latest = hist.groupBy("table").agg(F.max_by("row_count", "run_at").alias("row_count"))
    return {r["table"]: r["row_count"] for r in latest.collect()}


def run_contracts(lake: Lake, layers: list[str], contracts: dict[str, Contract] | None = None,
                  store: bool = True, today: datetime | None = None) -> list[Result]:
    contracts = contracts or load_contracts()
    today = today or datetime.now(timezone.utc)
    previous = _previous_counts(lake)
    results: list[Result] = []
    counts: dict[str, int] = {}
    for c in contracts.values():
        if c.layer not in layers:
            continue
        if not lake.exists(c.layer, c.name):
            results.append(Result(c.table, "table exists", "exists", "error", False, 0, "table missing"))
            continue
        df = lake.read(c.layer, c.name)
        counts[c.table] = df.count()
        results += check_schema(c, df)
        results += [run_check(lake, c, df, chk, today) for chk in c.checks]
        vol = check_volume(c, counts[c.table], previous.get(c.table))
        if vol:
            results.append(vol)
    if store:
        _store(lake, results, counts, today)
    return results


def _store(lake: Lake, results: list[Result], counts: dict[str, int], run_at: datetime) -> None:
    run_id = uuid.uuid4().hex[:12]
    rows = [(run_id, run_at.replace(tzinfo=None), r.table, r.check, r.kind, r.severity, r.passed,
             r.failed_rows, r.detail[:1000], counts.get(r.table)) for r in results]
    schema = ("run_id string, run_at timestamp, table string, check string, kind string, severity string, "
              "passed boolean, failed_rows bigint, detail string, row_count bigint")
    lake.append(lake.spark.createDataFrame(rows, schema), *RESULTS)
    log.info("stored %d results as run %s", len(rows), run_id)
