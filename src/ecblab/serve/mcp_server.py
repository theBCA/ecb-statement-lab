"""MCP server: the same read-only queries as tools any MCP client can call (Claude Code,
Claude Desktop, or the `ecblab ask` agent). Runs over stdio.

Tools return JSON text. Errors in the caller's input come back as a readable message
the model can act on (pick another date, fix the SQL) instead of a crash.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from ecblab.serve.store import QueryError, Store

INSTRUCTIONS = """Data on European Central Bank monetary policy statements, 1999-2025.
For each meeting: the statement, which sentences changed vs the previous statement,
an LLM stance label per change (hawkish/dovish/neutral, topic), a meeting score
stance_shift (>0 = more hawkish than the previous statement) and intraday euro rates
moves from EA-MPD (ois2y_conference_bp = 2-year OIS move in the press-conference
window, in basis points; ois2y_release_bp = move at the rate decision).
Answer only from tool results; say so when the data does not cover a question."""


def _out(fn, *a, **kw) -> str:
    try:
        return json.dumps(fn(*a, **kw), default=str)
    except QueryError as e:
        return json.dumps({"error": str(e)})


def create_server(db: Path | str) -> MCPServer:
    store = Store(db)
    srv = MCPServer("ecblab", instructions=INSTRUCTIONS)

    @srv.tool()
    def list_meetings(president: str | None = None, year_from: int | None = None,
                      year_to: int | None = None, limit: int = 50) -> str:
        """List ECB meetings with stance_shift and the 2y OIS moves. Filter by president
        name (partial, e.g. 'draghi') and year range."""
        return _out(store.meetings, president, year_from, year_to, limit)

    @srv.tool()
    def get_meeting(date: str) -> str:
        """All scores and market moves for one meeting (date YYYY-MM-DD), plus the statement URL."""
        return _out(store.meeting, date)

    @srv.tool()
    def get_changes(date: str, stance: str | None = None, topic: str | None = None,
                    limit: int = 60) -> str:
        """Sentence changes in that meeting's statement vs the previous one, with their labels.
        stance: hawkish|dovish|neutral. topic: policy_rates, forward_guidance, inflation, growth,
        risks, balance_sheet, financial_conditions, other."""
        return _out(store.changes, date, stance, topic, limit)

    @srv.tool()
    def rank_meetings(by: str = "stance_shift", n: int = 10, ascending: bool = False) -> str:
        """Top meetings by a score (stance_shift, net_hawkishness, net_policy, net_outlook) or a
        market move (ois2y_conference_bp, de10y_conference_bp, ...). ascending=true for the lowest."""
        return _out(store.rank, by, n, ascending)

    @srv.tool()
    def event_study_results() -> str:
        """Phase 7 regression results: does stance_shift explain the rates move? Coefficients,
        p-values, out-of-sample tests, robustness checks."""
        return _out(store.event_study)

    @srv.tool()
    def describe_tables() -> str:
        """Tables and columns available to run_sql."""
        return _out(store.schema)

    @srv.tool()
    def run_sql(query: str) -> str:
        """Read-only DuckDB SQL (one SELECT/WITH, max 200 rows) for questions the other tools
        do not cover. Call describe_tables first."""
        return _out(store.sql, query)

    return srv


def main() -> None:
    create_server(os.environ.get("ECBLAB_DB", "data/serve/ecblab.duckdb")).run("stdio")


if __name__ == "__main__":
    main()
