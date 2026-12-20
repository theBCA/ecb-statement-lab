"""Silver: typed, de-duplicated, parsed. One row per real-world thing.

Each table is rebuilt from Bronze on every run. The data is small (MBs), and a
full rebuild is deterministic: the same Bronze always gives the same Silver, so
a parser fix is applied to all history just by re-running.

Tables
    statements            one row per meeting page (latest fetched version)
    statement_sentences   one row per sentence of the prepared statement
    market_daily          one row per (series, business day)
    eampd_windows         one row per (event, window, instrument), latest dataset release
    sentence_alignment    one row per alignment op between a statement and the previous one
    change_label          one LLM label per changed sentence (only once `ecblab llm load` has landed them)
"""
from __future__ import annotations

import os

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F
from pyspark.sql import types as T

from ecblab.lake.core import Lake

PARSED_SCHEMA = T.StructType(
    [
        T.StructField("speakers", T.StringType()),
        T.StructField("boundary_rule", T.StringType()),
        T.StructField(
            "paragraphs",
            T.ArrayType(
                T.StructType(
                    [
                        T.StructField("paragraph_idx", T.IntegerType()),
                        T.StructField("heading", T.StringType()),
                        T.StructField("text", T.StringType()),
                        T.StructField("sentences", T.ArrayType(T.StringType())),
                    ]
                )
            ),
        ),
        T.StructField("qa_text", T.StringType()),
        T.StructField("qa_paragraph_count", T.IntegerType()),
        T.StructField("parse_error", T.StringType()),
        T.StructField(
            "qa",
            T.ArrayType(
                T.StructType(
                    [
                        T.StructField("paragraph_idx", T.IntegerType()),
                        T.StructField("role", T.StringType()),
                        T.StructField("sentences", T.ArrayType(T.StringType())),
                    ]
                )
            ),
        ),
    ]
)


def _parse_udf(html: str | None):
    """Runs on the executors. Imports inside so the function pickles cleanly.

    A page that fails to parse becomes a row with parse_error set instead of
    killing the job: one broken page must not block 300 good ones.
    """
    from ecblab.text.parse import parse_statement, strip_turn_label
    from ecblab.text.sentences import split_sentences

    if html is None:
        return (None, "none", [], None, 0, "empty html", [])
    try:
        p = parse_statement(html)
    except Exception as exc:  # noqa: BLE001 - recorded, surfaced by the checks
        return (None, "none", [], None, 0, f"{type(exc).__name__}: {exc}", [])
    paragraphs = [(x.idx, x.heading, x.text, split_sentences(x.text)) for x in p.paragraphs]
    qa = [(i, role, split_sentences(strip_turn_label(t))) for i, (t, role) in enumerate(zip(p.qa_paragraphs, p.qa_roles, strict=True))]
    return (p.speakers, p.boundary_rule, paragraphs, "\n\n".join(p.qa_paragraphs), len(p.qa_paragraphs), None, qa)


parse_statement_udf = F.udf(_parse_udf, PARSED_SCHEMA)


def _is_boilerplate(sentence: str | None) -> bool | None:
    from ecblab.text.sentences import is_boilerplate

    return None if sentence is None else is_boilerplate(sentence)


is_boilerplate_udf = F.udf(_is_boilerplate, T.BooleanType())


def _latest(df: DataFrame, *keys: str) -> DataFrame:
    w = Window.partitionBy(*keys).orderBy(F.col("fetched_at").desc(), F.col("source_sha256"))
    return df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


def build_eampd_windows(lake: Lake) -> DataFrame:
    raw = lake.read("bronze", "eampd_raw")
    # Only the newest dataset release: a later release revises earlier numbers.
    newest = raw.agg(F.max("fetched_at").alias("fetched_at"))
    raw = raw.join(newest, "fetched_at", "inner")
    date_col = F.coalesce(
        F.expr("try_to_timestamp(date_raw, 'yyyy-MM-dd')"),
        F.expr("try_to_timestamp(date_raw, 'dd/MM/yyyy')"),
    ).cast("date")
    window = (
        F.when(F.col("sheet") == "Press Release Window", "press_release")
        .when(F.col("sheet") == "Press Conference Window", "press_conference")
        .when(F.col("sheet") == "Monetary Event Window", "monetary_event")
    )
    pct_instruments = ["STOXX50", "SX7E", "EURUSD", "EURGBP", "EURJPY"]
    return raw.select(
        date_col.alias("event_date"),
        F.col("date_raw"),
        window.alias("window"),
        F.col("instrument"),
        F.expr("try_cast(value_raw AS DOUBLE)").alias("change"),
        F.when(F.col("instrument").isin(pct_instruments), "pct").otherwise("bp").alias("unit"),
        "source_sha256",
        "fetched_at",
    )


def build_statements(lake: Lake, eampd: DataFrame) -> DataFrame:
    raw = _latest(lake.read("bronze", "statements_raw"), "meeting_date")
    parsed = raw.withColumn("p", parse_statement_udf("html"))

    # Authoritative calendar of monetary policy press conferences.
    calendar = eampd.filter("window = 'press_conference'").select("event_date").distinct()
    coverage_end = eampd.agg(F.max("event_date")).first()[0]
    in_calendar = calendar.withColumn("_in_cal", F.lit(True)).withColumnRenamed("event_date", "meeting_date")

    return (
        parsed.join(in_calendar, "meeting_date", "left")
        .select(
            "meeting_date",
            "source_url",
            F.col("p.speakers").alias("speakers"),
            F.col("p.boundary_rule").alias("boundary_rule"),
            F.size("p.paragraphs").alias("n_paragraphs"),
            F.array_join(F.transform("p.paragraphs", lambda x: x["text"]), "\n\n").alias("statement_text"),
            F.col("p.qa_text").alias("qa_text"),
            F.col("p.qa_paragraph_count").alias("qa_paragraph_count"),
            # True: in the EA-MPD calendar. False: inside its coverage but absent
            # (stress test results, hearings). Null: after coverage, unknown yet.
            F.when(F.col("_in_cal"), True)
            .when(F.col("meeting_date") <= F.lit(coverage_end), False)
            .alias("is_policy_meeting"),
            F.col("p.parse_error").alias("parse_error"),
            F.col("p.paragraphs").alias("paragraphs"),
            F.col("p.qa").alias("qa"),
            "source_sha256",
            "fetched_at",
        )
        .withColumn("n_chars", F.length("statement_text"))
    )


def build_sentences(statements: DataFrame) -> DataFrame:
    paras = statements.select("meeting_date", F.explode("paragraphs").alias("para"))
    sents = paras.select(
        "meeting_date",
        F.col("para.paragraph_idx").alias("paragraph_idx"),
        F.col("para.heading").alias("heading"),
        F.posexplode("para.sentences").alias("sentence_idx", "sentence"),
    )
    order = Window.partitionBy("meeting_date").orderBy("paragraph_idx", "sentence_idx")
    return (
        sents.withColumn("sentence_seq", F.row_number().over(order) - 1)
        .withColumn("sentence_id", F.format_string("%s-%04d", F.col("meeting_date").cast("string"), "sentence_seq"))
        .withColumn("n_chars", F.length("sentence"))
        .withColumn("is_boilerplate", is_boilerplate_udf("sentence"))
        .select(
            "sentence_id", "meeting_date", "sentence_seq", "paragraph_idx", "sentence_idx",
            "heading", "sentence", "n_chars", "is_boilerplate",
        )
    )


def build_qa_sentences(statements: DataFrame) -> DataFrame:
    """Press-conference Q&A, one row per sentence, with the speaker role.

    role = 'question' (journalist) or 'answer' (ECB). Only answers are labelled: the
    market listens to what the ECB says, a question's tone is the journalist's.
    """
    paras = statements.select("meeting_date", F.explode("qa").alias("p"))
    sents = paras.select(
        "meeting_date",
        F.col("p.paragraph_idx").alias("paragraph_idx"),
        F.col("p.role").alias("role"),
        F.posexplode("p.sentences").alias("sentence_idx", "sentence"),
    )
    order = Window.partitionBy("meeting_date").orderBy("paragraph_idx", "sentence_idx")
    return (
        sents.withColumn("qa_seq", F.row_number().over(order) - 1)
        .withColumn("qa_sentence_id", F.format_string("%s#Q%05d", F.col("meeting_date").cast("string"), "qa_seq"))
        .withColumn("n_chars", F.length("sentence"))
        .select("qa_sentence_id", "meeting_date", "qa_seq", "paragraph_idx", "sentence_idx", "role", "sentence", "n_chars")
    )


ALIGN_SCHEMA = T.ArrayType(
    T.StructType(
        [
            T.StructField("op", T.StringType()),
            T.StructField("old_idx", T.IntegerType()),
            T.StructField("new_idx", T.IntegerType()),
            T.StructField("similarity", T.DoubleType()),
            T.StructField("removed", T.StringType()),
            T.StructField("inserted", T.StringType()),
        ]
    )
)


@F.udf(ALIGN_SCHEMA)
def _align_udf(old: list[str] | None, new: list[str] | None):
    from dataclasses import astuple

    from ecblab.text.diff import align

    return [astuple(op) for op in align(old or [], new or [])]


def build_sentence_alignment(statements: DataFrame, sentences: DataFrame) -> DataFrame:
    """Each statement against the previous one, sentence by sentence.

    Pairs are consecutive statements of policy meetings (non-policy pages such
    as stress-test results would make meaningless diffs). Boilerplate lines
    ("Good afternoon") are left out before aligning.
    """
    meetings = statements.filter("is_policy_meeting IS DISTINCT FROM FALSE AND parse_error IS NULL").select(
        "meeting_date", F.lag("meeting_date").over(Window.orderBy("meeting_date")).alias("prev_meeting_date")
    )
    # sort_array on a struct sorts by its first field: sentences in reading order.
    per_meeting = (
        sentences.filter("NOT is_boilerplate")
        .groupBy("meeting_date")
        .agg(F.sort_array(F.collect_list(F.struct("sentence_seq", "sentence_id", "sentence"))).alias("s"))
    )
    cur, prev = per_meeting.alias("cur"), per_meeting.alias("prev")
    pairs = (
        meetings.filter("prev_meeting_date IS NOT NULL")
        .join(cur, "meeting_date")
        .join(prev, F.col("prev_meeting_date") == F.col("prev.meeting_date"))
        .select(
            F.col("cur.meeting_date").alias("meeting_date"),
            "prev_meeting_date",
            F.col("cur.s").alias("cur_s"),
            F.col("prev.s").alias("prev_s"),
        )
    )
    ops = pairs.select(
        "meeting_date", "prev_meeting_date", "cur_s", "prev_s",
        F.posexplode(_align_udf(F.col("prev_s.sentence"), F.col("cur_s.sentence"))).alias("align_seq", "o"),
    )
    pick = lambda arr, idx: F.when(F.col(idx).isNotNull(), F.element_at(F.col(arr), F.col(idx) + 1))  # noqa: E731
    return ops.select(
        "meeting_date",
        "prev_meeting_date",
        "align_seq",
        F.col("o.op").alias("op"),
        pick("prev_s", "o.old_idx").getField("sentence_id").alias("prev_sentence_id"),
        pick("cur_s", "o.new_idx").getField("sentence_id").alias("sentence_id"),
        pick("prev_s", "o.old_idx").getField("sentence").alias("prev_sentence"),
        pick("cur_s", "o.new_idx").getField("sentence").alias("sentence"),
        F.col("o.similarity").alias("similarity"),
        F.col("o.removed").alias("removed_words"),
        F.col("o.inserted").alias("inserted_words"),
    )


def build_market_daily(lake: Lake) -> DataFrame:
    raw = lake.read("bronze", "market_raw")
    typed = raw.select(
        "series",
        F.to_date("time_period").alias("obs_date"),
        F.expr("try_cast(nullif(obs_value, '') AS DOUBLE)").alias("value"),
        "obs_status",
        "source_sha256",
        "fetched_at",
    )
    # The open year is re-fetched daily; keep the most recent value per day.
    return _latest(typed, "series", "obs_date").withColumn("is_missing", F.col("value").isNull())


CHANGE_LABEL_FILE = ("ecb_llm", "change_label.jsonl")
CHANGE_LABEL_SCHEMA = (
    "change_id STRING, meeting_date DATE, align_seq BIGINT, op STRING, before_stance STRING, "
    "after_stance STRING, change_stance STRING, topic STRING, model STRING, effort STRING"
)


QA_LABEL_FILE = ("ecb_llm", "qa_label.jsonl")
QA_LABEL_SCHEMA = ("qa_sentence_id STRING, meeting_date DATE, stance STRING, topic STRING, "
                   "model STRING, effort STRING")


def build_qa_label(lake: Lake) -> DataFrame:
    return lake.spark.read.schema(QA_LABEL_SCHEMA).json(lake.landing(*QA_LABEL_FILE))


def build_change_label(lake: Lake) -> DataFrame:
    return lake.spark.read.schema(CHANGE_LABEL_SCHEMA).json(lake.landing(*CHANGE_LABEL_FILE))


def build_silver(lake: Lake) -> dict[str, int]:
    eampd = build_eampd_windows(lake)
    counts = {"eampd_windows": lake.overwrite(eampd, "silver", "eampd_windows")}
    eampd = lake.read("silver", "eampd_windows")

    # Written first, then read back: the parser UDF runs once. (.cache() would
    # do the same locally, but Databricks serverless compute does not support it.)
    counts["statements"] = lake.overwrite(build_statements(lake, eampd), "silver", "statements")
    statements = lake.read("silver", "statements")
    counts["statement_sentences"] = lake.overwrite(build_sentences(statements), "silver", "statement_sentences")
    sentences = lake.read("silver", "statement_sentences")
    counts["sentence_alignment"] = lake.overwrite(
        build_sentence_alignment(statements, sentences), "silver", "sentence_alignment"
    )
    counts["qa_sentences"] = lake.overwrite(build_qa_sentences(statements), "silver", "qa_sentences")
    counts["market_daily"] = lake.overwrite(build_market_daily(lake), "silver", "market_daily")
    # /Volumes paths are mounted on Databricks compute, so a plain exists() works there too.
    if os.path.exists(lake.landing(*CHANGE_LABEL_FILE)):
        counts["change_label"] = lake.overwrite(build_change_label(lake), "silver", "change_label")
    if os.path.exists(lake.landing(*QA_LABEL_FILE)):
        counts["qa_label"] = lake.overwrite(build_qa_label(lake), "silver", "qa_label")
    return counts
