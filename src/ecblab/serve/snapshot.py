"""Serving snapshot: the Gold/Silver tables the API needs, copied into one DuckDB file.

Why a snapshot and not Spark at request time: a Spark session takes seconds to
start and holds a JVM; the API answers in milliseconds from a file built once per
pipeline run. The lakehouse stays the source of truth: the snapshot is rebuilt from
it, never edited, and carries the build time and row counts so a stale file is visible.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import duckdb

# name in the snapshot -> SQL over the lake views registered below.
TABLES = {
    "meetings": """
        SELECT m.meeting_date, m.president, m.is_policy_meeting, m.has_statement,
               m.n_paragraphs, m.statement_chars, m.days_since_prev_event,
               s.source_url
        FROM dim_meeting m LEFT JOIN statements s USING (meeting_date)
        WHERE m.has_statement""",
    "reaction": "SELECT * FROM meeting_reaction",
    "stance": "SELECT * FROM meeting_stance",
    "changes": """
        SELECT a.meeting_date, a.prev_meeting_date, a.align_seq, a.op,
               a.prev_sentence, a.sentence, a.similarity, a.removed_words, a.inserted_words,
               l.before_stance, l.after_stance, l.change_stance, l.topic
        FROM sentence_alignment a
        LEFT JOIN change_label l ON l.meeting_date = a.meeting_date AND l.align_seq = a.align_seq
        WHERE a.op <> 'unchanged'""",
}
SOURCES = {
    "dim_meeting": ("gold", "dim_meeting"), "statements": ("silver", "statements"),
    "meeting_reaction": ("gold", "meeting_reaction"), "meeting_stance": ("gold", "meeting_stance"),
    "sentence_alignment": ("silver", "sentence_alignment"), "change_label": ("silver", "change_label"),
}


def build(lake, path: Path, study: Path | None = None) -> dict[str, int]:
    """Copy the serving tables from the lake into a fresh DuckDB file at `path`."""
    for view, (layer, table) in SOURCES.items():
        lake.read(layer, table).createOrReplaceTempView(view)
    frames = {name: lake.spark.sql(sql).toPandas() for name, sql in TABLES.items()}

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    counts = {}
    for name, df in frames.items():
        con.register("df", df)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM df")
        con.unregister("df")
        counts[name] = len(df)
    study_json = study.read_text() if study and study.exists() else None
    con.execute("CREATE TABLE meta (built_at TIMESTAMP, row_counts VARCHAR, event_study VARCHAR)")
    con.execute("INSERT INTO meta VALUES (?, ?, ?)",
                [datetime.now(timezone.utc).replace(tzinfo=None), json.dumps(counts), study_json])
    con.close()
    tmp.replace(path)  # atomic swap: a running API never sees a half-built file
    return counts
