"""Read-only queries over the serving snapshot. The API and the MCP tools both call this.

Safety for the free-form `sql` method, in layers:
1. The connection is opened read_only: DuckDB itself refuses any write.
2. External access is off: no read_csv('/etc/...'), no httpfs, no ATTACH of other files.
3. One statement, starting with SELECT or WITH; results are capped at MAX_ROWS.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb

MAX_ROWS = 200
SCORES = {"stance_shift", "net_hawkishness", "net_policy", "net_outlook"}
MOVES = {"ois2y_conference_bp", "ois2y_release_bp", "de2y_conference_bp", "de10y_conference_bp",
         "it10y_conference_bp", "eurusd_conference_pct", "stoxx50_conference_pct"}
STANCES = {"hawkish", "dovish", "neutral"}
_SQL_START = re.compile(r"^\s*(select|with)\b", re.I)


class QueryError(ValueError):
    """Bad input from a caller: shown to them, never a server error."""


def _clean(v):
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if hasattr(v, "item"):  # numpy scalars
        return _clean(v.item())
    return v


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"{path} not found: run `ecblab serve build` first")
        self.con = duckdb.connect(str(path), read_only=True, config={"enable_external_access": False})

    def _rows(self, sql: str, params: list | None = None, limit: int = MAX_ROWS) -> list[dict]:
        cur = self.con.cursor()  # one cursor per call: safe across the API's worker threads
        res = cur.execute(sql, params or [])
        cols = [d[0] for d in res.description]
        return [{c: _clean(v) for c, v in zip(cols, row, strict=False)} for row in res.fetchmany(limit)]

    # --- metadata -------------------------------------------------------------
    def meta(self) -> dict:
        built, counts, _ = self.con.cursor().execute("SELECT * FROM meta").fetchone()
        return {"built_at": built.isoformat(), "row_counts": json.loads(counts)}

    def event_study(self) -> dict:
        raw = self.con.cursor().execute("SELECT event_study FROM meta").fetchone()[0]
        if raw is None:
            raise QueryError("no event-study results in the snapshot: run `ecblab study` then rebuild")
        return json.loads(raw)

    # --- meetings -------------------------------------------------------------
    def meetings(self, president: str | None = None, year_from: int | None = None,
                 year_to: int | None = None, limit: int = 50) -> list[dict]:
        sql = """SELECT m.meeting_date, m.president, s.stance_shift, s.n_labelled,
                        r.ois2y_release_bp, r.ois2y_conference_bp, r.change_intensity
                 FROM meetings m
                 LEFT JOIN stance s USING (meeting_date)
                 LEFT JOIN reaction r USING (meeting_date)
                 WHERE (? IS NULL OR m.president ILIKE '%' || ? || '%')
                   AND (? IS NULL OR year(m.meeting_date) >= ?)
                   AND (? IS NULL OR year(m.meeting_date) <= ?)
                 ORDER BY m.meeting_date"""
        return self._rows(sql, [president, president, year_from, year_from, year_to, year_to],
                          min(limit, MAX_ROWS))

    def meeting(self, day: str) -> dict:
        d = self._date(day)
        rows = self._rows(
            """SELECT m.*, s.* EXCLUDE (meeting_key, meeting_date), r.* EXCLUDE (meeting_key, meeting_date, president)
               FROM meetings m
               LEFT JOIN stance s USING (meeting_date)
               LEFT JOIN reaction r USING (meeting_date)
               WHERE m.meeting_date = ?""", [d])
        if not rows:
            near = self._rows("SELECT meeting_date FROM meetings ORDER BY abs(date_diff('day', meeting_date, ?::DATE)) LIMIT 3", [d])
            raise QueryError(f"no ECB statement on {d}; nearest: {', '.join(r['meeting_date'] for r in near)}")
        return rows[0]

    def changes(self, day: str, stance: str | None = None, topic: str | None = None,
                limit: int = 100) -> list[dict]:
        d = self._date(day)
        if stance and stance not in STANCES:
            raise QueryError(f"stance must be one of {sorted(STANCES)}")
        self.meeting(d)  # clear error for a date without a statement
        return self._rows(
            """SELECT align_seq, op, prev_sentence, sentence, removed_words, inserted_words,
                      before_stance, after_stance, change_stance, topic
               FROM changes WHERE meeting_date = ?
                 AND (? IS NULL OR change_stance = ?) AND (? IS NULL OR topic = ?)
               ORDER BY align_seq""", [d, stance, stance, topic, topic], min(limit, MAX_ROWS))

    def rank(self, by: str = "stance_shift", n: int = 10, ascending: bool = False) -> list[dict]:
        """Most hawkish/dovish meetings by a score, or largest market moves."""
        if by not in SCORES | MOVES:
            raise QueryError(f"`by` must be one of {sorted(SCORES | MOVES)}")
        src = "stance" if by in SCORES else "reaction"
        order = "ASC" if ascending else "DESC"
        return self._rows(
            f"""SELECT t.meeting_date, m.president, t.{by}
                FROM {src} t JOIN meetings m USING (meeting_date)
                WHERE t.{by} IS NOT NULL ORDER BY t.{by} {order} LIMIT ?""", [min(n, 50)])

    # --- free-form SQL ----------------------------------------------------------
    def schema(self) -> dict[str, list[str]]:
        rows = self._rows("SELECT table_name, column_name, data_type FROM information_schema.columns "
                          "WHERE table_name <> 'meta' ORDER BY table_name, ordinal_position", limit=10_000)
        out: dict[str, list[str]] = {}
        for r in rows:
            out.setdefault(r["table_name"], []).append(f"{r['column_name']} {r['data_type']}")
        return out

    def sql(self, query: str) -> dict:
        q = query.strip().rstrip(";")
        if ";" in q or not _SQL_START.match(q):
            raise QueryError("only a single SELECT or WITH statement is allowed")
        try:
            rows = self._rows(q, limit=MAX_ROWS + 1)
        except duckdb.Error as e:
            raise QueryError(str(e).splitlines()[0]) from None
        return {"rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}

    @staticmethod
    def _date(day: str) -> str:
        try:
            return date.fromisoformat(str(day)[:10]).isoformat()
        except ValueError:
            raise QueryError(f"date must be YYYY-MM-DD, got {day!r}") from None
