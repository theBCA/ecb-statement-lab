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


def _orphans(child: DataFrame, parent: DataFrame, key: str, name: str) -> CheckResult:
    """Referential integrity: every key in the fact exists in the dimension."""
    bad = child.select(key).distinct().join(parent.select(key), key, "left_anti")
    n = bad.count()
    sample = [r[key] for r in bad.limit(3).collect()]
    return CheckResult(name, n == 0, f"{n} orphan keys {sample}" if n else "ok")


def run_gold_checks(lake: Lake) -> list[CheckResult]:
    g = lambda t: lake.read("gold", t)  # noqa: E731
    meeting, instrument, window = g("dim_meeting"), g("dim_instrument"), g("dim_window")
    reaction, daily, mart = g("fact_market_reaction"), g("fact_daily_move"), g("meeting_reaction")
    president = g("dim_president")

    eampd_obs = lake.read("silver", "eampd_windows").filter("change IS NOT NULL").count()
    fact_rows = reaction.count()

    speakers = (
        meeting.filter("has_statement AND is_policy_meeting")
        .join(president.select("president_key", "last_name"), "president_key")
        # Either the president of the day or a vice-president chairing in their place.
        .filter("NOT lower(speakers) LIKE concat('%', lower(last_name), '%') "
                "AND NOT lower(speakers) LIKE '%vice-president%'")
    )
    return [
        _unique(meeting, ["meeting_key"], "dim_meeting.meeting_key unique"),
        _unique(instrument, ["instrument_key"], "dim_instrument.instrument_key unique"),
        _unique(window, ["window_key"], "dim_window.window_key unique"),
        _unique(reaction, ["meeting_key", "window_key", "instrument_key"], "fact_market_reaction grain unique"),
        CheckResult("every EA-MPD observation matched exactly one window version", eampd_obs == fact_rows,
                    "ok" if eampd_obs == fact_rows else f"silver {eampd_obs} vs fact {fact_rows}"),
        _orphans(reaction, meeting, "meeting_key", "fact_market_reaction -> dim_meeting"),
        _orphans(reaction, instrument, "instrument_key", "fact_market_reaction -> dim_instrument"),
        _orphans(daily, meeting, "meeting_key", "fact_daily_move -> dim_meeting"),
        _orphans(daily, instrument, "instrument_key", "fact_daily_move -> dim_instrument"),
        _none(meeting, "president_key IS NULL", "every meeting has a president", ["meeting_date"]),
        CheckResult("statement chaired by the president of the day or a vice-president", speakers.count() == 0,
                    "ok" if speakers.count() == 0 else
                    f"{speakers.count()} rows {[r.meeting_date for r in speakers.limit(3).collect()]}"),
        _unique(mart, ["meeting_key"], "meeting_reaction one row per meeting"),
    ]
