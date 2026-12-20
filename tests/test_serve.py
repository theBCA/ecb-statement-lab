"""Serving layer on a tiny DuckDB snapshot: store queries, SQL guard, API routes, eval checker."""
import json
from datetime import date, datetime

import duckdb
import pytest
from fastapi.testclient import TestClient

from ecblab.serve.api import create_app
from ecblab.serve.ask_eval import Case, check
from ecblab.serve.store import QueryError, Store


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "s.duckdb"
    con = duckdb.connect(str(p))
    con.execute("CREATE TABLE meetings AS SELECT * FROM (VALUES (DATE '2022-07-21', 'Christine Lagarde', 'u1'),"
                " (DATE '2022-09-08', 'Christine Lagarde', 'u2')) t(meeting_date, president, source_url)")
    con.execute("CREATE TABLE stance AS SELECT * FROM (VALUES (1, DATE '2022-07-21', -0.05, 40), (2, DATE '2022-09-08', 0.10, 30))"
                " t(meeting_key, meeting_date, stance_shift, n_labelled)")
    con.execute("CREATE TABLE reaction AS SELECT * FROM (VALUES (1, DATE '2022-07-21', 'CL', 10.2, -6.2, 0.5),"
                " (2, DATE '2022-09-08', 'CL', 1.0, 4.0, 0.4))"
                " t(meeting_key, meeting_date, president, ois2y_release_bp, ois2y_conference_bp, change_intensity)")
    con.execute("CREATE TABLE changes AS SELECT * FROM (VALUES (DATE '2022-07-21', 1, 'added', NULL, 'We raise rates.', NULL, NULL,"
                " NULL, 'hawkish', 'hawkish', 'policy_rates')) t(meeting_date, align_seq, op, prev_sentence, sentence,"
                " removed_words, inserted_words, before_stance, after_stance, change_stance, topic)")
    con.execute("CREATE TABLE meta (built_at TIMESTAMP, row_counts VARCHAR, event_study VARCHAR)")
    con.execute("INSERT INTO meta VALUES (?, ?, ?)", [datetime(2026, 12, 20), json.dumps({"meetings": 2}),
                                                      json.dumps({"h1": [{"term": "stance_shift", "coef": 5.6, "p": 0.017}]})])
    con.close()
    return p


def test_store_queries_and_clear_errors(db):
    st = Store(db)
    assert st.meeting("2022-07-21")["ois2y_conference_bp"] == -6.2
    assert st.rank("stance_shift", 1)[0]["meeting_date"] == "2022-09-08"
    assert st.changes("2022-07-21", stance="hawkish")[0]["topic"] == "policy_rates"
    with pytest.raises(QueryError, match="nearest: 2022-07-21"):
        st.meeting("2022-07-20")
    with pytest.raises(QueryError):
        st.rank("1; DROP TABLE x")


@pytest.mark.parametrize("q", ["DELETE FROM meetings", "SELECT 1; SELECT 2", "COPY meetings TO 'x.csv'",
                               "SELECT * FROM read_csv('/etc/passwd')", "CREATE TABLE t AS SELECT 1",
                               "WITH x AS (SELECT 1) INSERT INTO meetings SELECT * FROM x"])
def test_sql_guard_blocks_writes_and_file_access(db, q):
    with pytest.raises(QueryError):
        Store(db).sql(q)


def test_sql_returns_rows(db):
    r = Store(db).sql("SELECT count(*) AS n FROM meetings")
    assert r == {"rows": [{"n": 2}], "truncated": False}


def test_api_routes(db):
    c = TestClient(create_app(db))
    assert c.get("/health").json()["status"] == "ok"
    assert len(c.get("/meetings", params={"president": "lagarde"}).json()) == 2
    assert c.get("/meetings/2022-07-21").json()["stance_shift"] == -0.05
    assert c.get("/meetings/2022-07-20").status_code == 404
    assert c.get("/meetings/not-a-date").status_code == 400
    assert c.get("/rank", params={"by": "nope"}).status_code == 400
    assert c.post("/sql", json={"query": "DROP TABLE meetings"}).status_code == 400
    assert c.get("/event-study").json()["h1"][0]["coef"] == 5.6


def test_eval_checker():
    assert check(Case("a", "", [-0.0469], 0.002), "The stance_shift was **-0.047**.")
    assert check(Case("b", "", [-6.22], 0.15), "2-year OIS fell -6.2 bp.")
    assert not check(Case("c", "", [3.0], 0), "There were 4 meetings.")
    assert check(Case("t", "", ["financial_conditions"]), "Mostly **financial conditions** (25 changes).")
    assert check(Case("d", "", [], refuse=True), "The data only covers the ECB, not the Federal Reserve.")
    assert not check(Case("e", "", [], refuse=True), "The Fed hiked; 2-year yields rose 5 bp.")
