"""End-to-end Bronze -> Silver on a tiny landing zone, with local Spark + Delta.

Skipped when PySpark or Java 17/21 is not available (set JAVA_HOME; see .envrc.example).
"""
import io
import os
from datetime import date, datetime

import openpyxl
import pytest

pyspark = pytest.importorskip("pyspark")
if not os.environ.get("JAVA_HOME"):
    pytest.skip("JAVA_HOME not set (Spark 4 needs Java 17 or 21)", allow_module_level=True)

from ecblab.gold.runner import build_gold  # noqa: E402
from ecblab.lake.bronze import build_bronze  # noqa: E402
from ecblab.lake.core import Lake, get_spark  # noqa: E402
from ecblab.lake.silver import build_silver  # noqa: E402
from ecblab.landing import LandingZone  # noqa: E402
from ecblab.llm.run import change_id, load_qa  # noqa: E402
from ecblab.llm.run import load as load_labels  # noqa: E402
from ecblab.quality.engine import Contract, check_schema, run_contracts  # noqa: E402


def statement_page(body: str) -> bytes:
    return (f'<html><main><div class="section"><h2>Christine Lagarde, President of the ECB</h2>{body}'
            "</div></main></html>").encode()


def eampd_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet in ("Press Release Window", "Press Conference Window", "Monetary Event Window"):
        ws = wb.create_sheet(sheet)
        ws.append(["date", "OIS_2Y", "DE2Y", "EURUSD"])
        ws.append([datetime(2024, 1, 25), -2.6, -2.7, 0.06])  # Excel date
        ws.append(["07/03/2024", -1.0, -1.5, 0.10])  # 'dd/mm/yyyy' text, as in the 2025 rows
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("lab")
    zone = LandingZone(root / "landing")

    zone.write("ecb_statements", "2024-01-25", "u1", statement_page(
        "<p>The Governing Council decided to keep rates unchanged. Inflation is 2.9 per cent.</p>"
        "<h2>Inflation</h2><p>Inflation fell. Wages rose.</p><p>We are now ready to take your questions.</p>"
        "<p>Question: Why?</p><p>Lagarde: Because inflation fell.</p>"), ".html")
    zone.write("ecb_statements", "2024-02-11", "u2", statement_page(  # not in the EA-MPD calendar
        "<p>Results of the stress test.</p>"), ".html")
    zone.write("ecb_statements", "2026-12-17", "u3", statement_page(  # after EA-MPD coverage
        "<p>The Governing Council decided to keep rates unchanged. Inflation is 2.1 per cent.</p>"
        "<p>Trade tensions are rising.</p><p>We are now ready to take your questions.</p>"), ".html")

    # Two series whose CSVs order their columns differently (the real YC vs EXR files).
    zone.write("ecb_market", "ea_aaa_2y/2024", "m1",
               b"KEY,FREQ,TIME_PERIOD,OBS_VALUE,OBS_STATUS\nYC,B,2024-01-24,2.663,A\nYC,B,2024-01-25,2.595,A\n", ".csv")
    zone.write("ecb_market", "eurusd/2024", "m2",
               b"KEY,TIME_PERIOD,OBS_VALUE,OBS_STATUS,TITLE\nFX,2024-01-01,,H,\"rate, USD\"\n"
               b"FX,2024-01-25,1.0893,A,\"rate, USD\"\n", ".csv")
    # Open-year refresh: same file re-landed later with a revised value.
    zone.write("ecb_market", "ea_aaa_2y/2024", "m1",
               b"KEY,FREQ,TIME_PERIOD,OBS_VALUE,OBS_STATUS\nYC,B,2024-01-24,2.663,A\nYC,B,2024-01-25,2.600,A\n", ".csv")

    zone.write("ecb_eampd", "Dataset_EA-MPD/abc", "u4", eampd_xlsx(), ".xlsx")

    lake = Lake(get_spark("test"), landing_root=str(root / "landing"), base_path=str(root / "lake"))
    first, second = build_bronze(lake), build_bronze(lake)
    build_silver(lake)
    # Stand-in for the LLM run (ecblab llm label/load): fixed labels, same loader.
    fake = {"modified": [("hawkish", "policy_rates")], "added": [("hawkish", "inflation")],
            "deleted": [("dovish", "risks"), ("neutral", "other")]}
    labels = []
    for c in lake.read("silver", "sentence_alignment").filter("op <> 'unchanged'").orderBy("align_seq").collect():
        stance, topic = fake[c.op].pop(0)
        labels.append({"change_id": change_id(str(c.meeting_date), c.align_seq), "meeting_date": str(c.meeting_date),
                       "align_seq": c.align_seq, "op": c.op,
                       "before_stance": "neutral" if c.prev_sentence else None,
                       "after_stance": "hawkish" if c.sentence else None,
                       "change_stance": stance, "topic": topic, "model": "fake", "effort": "low"})
    load_labels(lake, labels)
    # Q&A: the fixture's one answer sentence, labelled hawkish on policy rates.
    qa = [{"qa_sentence_id": r.qa_sentence_id, "meeting_date": str(r.meeting_date), "stance": "hawkish",
           "topic": "policy_rates", "model": "fake", "effort": "low"}
          for r in lake.read("silver", "qa_sentences").filter("role = 'answer'").collect()]
    load_qa(lake, qa)
    build_gold(lake)
    return lake, first, second


@pytest.fixture(scope="module")
def lake(built):
    return built[0]


def rows(lake, table, order):
    return [r.asDict() for r in lake.read("silver", table).orderBy(*order).collect()]


def test_bronze_is_idempotent(built):
    _, first, second = built
    assert first == {"statements_raw": 3, "market_raw": 4, "eampd_raw": 18}
    assert second == {"statements_raw": 0, "market_raw": 0, "eampd_raw": 0}


def test_market_columns_matched_by_name_not_position(lake):
    got = {(r["series"], r["obs_date"]): (r["value"], r["obs_status"], r["is_missing"])
           for r in rows(lake, "market_daily", ["series", "obs_date"])}
    assert got == {
        ("eurusd", date(2024, 1, 1)): (None, "H", True),
        ("eurusd", date(2024, 1, 25)): (1.0893, "A", False),
        ("ea_aaa_2y", date(2024, 1, 24)): (2.663, "A", False),
        ("ea_aaa_2y", date(2024, 1, 25)): (2.600, "A", False),  # the re-landed value wins
    }


def test_eampd_parses_both_date_formats_and_units(lake):
    ea = rows(lake, "eampd_windows", ["event_date", "window", "instrument"])
    assert {r["event_date"] for r in ea} == {date(2024, 1, 25), date(2024, 3, 7)}
    units = {r["instrument"]: r["unit"] for r in ea}
    assert units == {"OIS_2Y": "bp", "DE2Y": "bp", "EURUSD": "pct"}
    assert len(ea) == 2 * 3 * 3


def test_statements_policy_flag_and_boundary(lake):
    st = {r["meeting_date"]: r for r in rows(lake, "statements", ["meeting_date"])}
    assert st[date(2024, 1, 25)]["is_policy_meeting"] is True
    assert st[date(2024, 2, 11)]["is_policy_meeting"] is False  # inside coverage, not in calendar
    assert st[date(2026, 12, 17)]["is_policy_meeting"] is None  # after coverage: unknown
    assert st[date(2024, 1, 25)]["boundary_rule"] == "closing_sentence"
    assert st[date(2024, 1, 25)]["qa_text"] == "Question: Why?\n\nLagarde: Because inflation fell."


def test_sentences_keep_order_and_headings(lake):
    se = [r for r in rows(lake, "statement_sentences", ["sentence_id"]) if r["meeting_date"] == date(2024, 1, 25)]
    assert [(r["sentence_id"], r["heading"], r["sentence"]) for r in se] == [
        ("2024-01-25-0000", None, "The Governing Council decided to keep rates unchanged."),
        ("2024-01-25-0001", None, "Inflation is 2.9 per cent."),
        ("2024-01-25-0002", "Inflation", "Inflation fell."),
        ("2024-01-25-0003", "Inflation", "Wages rose."),
    ]


# ---------- gold ----------

def gold(lake, table, order):
    return [r.asDict() for r in lake.read("gold", table).orderBy(*order).collect()]


def test_window_scd2_join_picks_the_version_valid_on_the_event_date(lake):
    rows = gold(lake, "fact_market_reaction", ["meeting_key", "window_key", "instrument_key"])
    # Both fixture events are in 2024, after the July 2022 change: version 2 only.
    assert {r["window_key"] for r in rows} == {"press_release_v2", "press_conference_v2", "monetary_event_v2"}
    assert len(rows) == 2 * 3 * 3


def test_dim_meeting_merges_calendar_and_pages(lake):
    m = {r["meeting_date"]: r for r in gold(lake, "dim_meeting", ["meeting_date"])}
    assert set(m) == {date(2024, 1, 25), date(2024, 2, 11), date(2024, 3, 7), date(2026, 12, 17)}
    assert (m[date(2024, 3, 7)]["in_eampd"], m[date(2024, 3, 7)]["has_statement"]) == (True, False)
    assert m[date(2024, 2, 11)]["is_policy_meeting"] is False
    assert m[date(2026, 12, 17)]["is_policy_meeting"] is None
    assert {r["president"] for r in m.values()} == {"Christine Lagarde"}
    assert m[date(2024, 1, 25)]["chaired_by_president"] is True


def test_daily_move_is_an_as_of_join_with_a_lookback_cap(lake):
    rows = gold(lake, "fact_daily_move", ["meeting_key", "instrument_key"])
    # ea_aaa_2y: 2024-01-24 -> 2024-01-25 (re-landed 2.600): -6.3 bp.
    # eurusd: the only earlier value is a holiday (missing) 24 days before: no row.
    assert [(r["instrument_key"], r["prev_date"], round(r["change"], 6)) for r in rows] == [
        ("ea_aaa_2y", date(2024, 1, 24), -6.3)]


def test_meeting_reaction_pivots_one_row_per_meeting(lake):
    rows = gold(lake, "meeting_reaction", ["meeting_date"])
    by_date = {r["meeting_date"]: r for r in rows}
    assert set(by_date) == {date(2024, 1, 25), date(2026, 12, 17)}  # has a statement, not a non-policy event
    r = by_date[date(2024, 1, 25)]
    assert (r["ois2y_release_bp"], r["de2y_conference_bp"], r["eurusd_conference_pct"]) == (-2.6, -2.7, 0.06)


# ---------- statement diff ----------

def test_alignment_pairs_consecutive_policy_statements(lake):
    rows = [r.asDict() for r in lake.read("silver", "sentence_alignment").orderBy("align_seq").collect()]
    # 2024-02-11 (stress test, not a policy meeting) is skipped: 2026-12-17 is compared with 2024-01-25.
    assert {(r["meeting_date"], r["prev_meeting_date"]) for r in rows} == {(date(2026, 12, 17), date(2024, 1, 25))}
    assert [(r["op"], r["removed_words"], r["inserted_words"]) for r in rows] == [
        ("unchanged", None, None),
        ("modified", "2.9", "2.1"),
        ("deleted", "inflation fell", None),
        ("deleted", "wages rose", None),
        ("added", None, "trade tensions are rising"),
    ]
    assert rows[1]["prev_sentence_id"] == "2024-01-25-0001" and rows[1]["sentence_id"] == "2026-12-17-0001"


def test_meeting_text_change_summarises_the_alignment(lake):
    [t] = [r.asDict() for r in lake.read("gold", "meeting_text_change").collect()]
    assert (t["n_sentences"], t["n_unchanged"], t["n_modified"], t["n_added"], t["n_deleted"]) == (3, 1, 1, 1, 2)
    assert t["is_projection_month"] is True and t["prev_statement_is_short"] is True
    mart = {r.meeting_date: r for r in lake.read("gold", "meeting_reaction").collect()}
    assert mart[date(2026, 12, 17)].n_modified == 1 and mart[date(2024, 1, 25)].n_modified is None


def test_meeting_stance_nets_the_change_labels(lake):
    [m] = [r.asDict() for r in lake.read("gold", "meeting_stance").collect()]
    assert (m["n_labelled"], m["n_hawkish"], m["n_dovish"], m["n_neutral"]) == (4, 2, 1, 1)
    assert m["net_hawkishness"] == 0.25 and m["net_policy"] == 1
    # Fixture sentence stances: before = neutral, after = hawkish -> modified +1, added +1, deleted 0.
    assert m["stance_shift"] == 0.5


# ---------- data contracts ----------

def test_all_contracts_hold_on_the_fixture(lake):
    results = run_contracts(lake, ["bronze", "silver", "gold"], store=False)
    # Fixture statements are a few lines long, so the "too short" check fires by design.
    blocking = [r for r in results if r.blocking and "short" not in r.check]
    assert blocking == []
    assert {r.table for r in results} >= {"silver.statements", "gold.fact_market_reaction"}


def test_results_are_stored_and_volume_compares_with_the_last_run(lake):
    run_contracts(lake, ["silver"])
    history = lake.read("ops", "dq_results")
    assert history.select("run_id").distinct().count() == 1
    assert history.filter("table = 'silver.statements'").select("row_count").first()[0] == 3

    # Simulate a broken load: silver.statements loses a row.
    st = lake.read("silver", "statements")
    lake.overwrite(st.limit(2), "silver", "statements")
    try:
        vol = [r for r in run_contracts(lake, ["silver"]) if r.kind == "volume" and r.table == "silver.statements"]
        assert len(vol) == 1 and not vol[0].passed and vol[0].severity == "warn"
        assert "3 -> 2" in vol[0].detail
    finally:
        lake.overwrite(st, "silver", "statements")


def test_schema_drift_is_classified(lake):
    contract = Contract.parse("""
table = "silver.x"
[columns]
a = { type = "int", nullable = false }
b = { type = "string" }
""")
    df = lake.spark.createDataFrame([(None, 1.5, "new")], "a int, b double, c string")
    by_check = {r.check: r for r in check_schema(contract, df)}
    assert not by_check["schema matches contract"].passed            # b changed type: error
    assert "b is double" in by_check["schema matches contract"].detail
    assert by_check["no undeclared columns"].severity == "warn"      # c is new: warn only
    assert not by_check["required columns are not null"].passed      # a is NULL


def test_qa_sentences_and_stance(lake):
    rows = lake.read("silver", "qa_sentences").orderBy("qa_seq").collect()
    assert [(r.role, r.sentence) for r in rows] == [("question", "Why?"), ("answer", "Because inflation fell.")]
    q = lake.read("gold", "meeting_qa_stance").collect()
    assert len(q) == 1 and q[0].qa_net == 1.0 and q[0].qa_net_policy == 1.0 and q[0].qa_net_prev is None
