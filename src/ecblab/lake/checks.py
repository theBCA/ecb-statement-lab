"""Hard expectations on Silver. A failed check makes the build exit non-zero.

Phase 4 turns this into a proper data quality layer (expectations as data,
results stored as a table). For now: the invariants the analysis relies on.
"""
from __future__ import annotations

from dataclasses import dataclass

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from ecblab.lake.core import Lake


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    detail: str


def _unique(df: DataFrame, keys: list[str], name: str) -> CheckResult:
    dupes = df.groupBy(*keys).count().filter("count > 1")
    n = dupes.count()
    sample = [tuple(r[k] for k in keys) for r in dupes.limit(3).collect()]
    return CheckResult(name, n == 0, f"{n} duplicate keys {sample}" if n else "ok")


def _none(df: DataFrame, condition: str, name: str, show: list[str]) -> CheckResult:
    bad = df.filter(condition)
    n = bad.count()
    sample = [tuple(r[c] for c in show) for r in bad.select(*show).limit(3).collect()]
    return CheckResult(name, n == 0, f"{n} rows {sample}" if n else "ok")


def run_checks(lake: Lake) -> list[CheckResult]:
    st = lake.read("silver", "statements")
    se = lake.read("silver", "statement_sentences")
    md = lake.read("silver", "market_daily")
    ea = lake.read("silver", "eampd_windows")
    return [
        _unique(st, ["meeting_date"], "statements.meeting_date unique"),
        _none(st, "parse_error IS NOT NULL", "statements parse without error", ["meeting_date", "parse_error"]),
        _none(st, "is_policy_meeting AND boundary_rule = 'none'",
              "policy meetings have a statement/Q&A boundary", ["meeting_date"]),
        _none(st, "is_policy_meeting AND n_paragraphs < 3",
              "policy statements are not suspiciously short", ["meeting_date", "n_paragraphs"]),
        _unique(se, ["sentence_id"], "sentences.sentence_id unique"),
        _unique(md, ["series", "obs_date"], "market_daily (series, obs_date) unique"),
        _none(md, "is_missing AND (obs_status IS NULL OR obs_status NOT IN ('H','L','M','Q'))",
              "market values are missing only with a stated reason", ["series", "obs_date", "obs_status"]),
        _none(ea, "event_date IS NULL", "EA-MPD dates all parse", ["date_raw"]),
        _none(ea, "window IS NULL", "EA-MPD windows all recognised", ["instrument"]),
    ]
