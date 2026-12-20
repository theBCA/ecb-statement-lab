# Phase 8: Serving API and research assistant

## Goal
Make the results usable by people who will not open a notebook: a portfolio manager
asking "how did 2-year rates react the last time the ECB turned this dovish?" should
get a sourced answer in seconds.

## Design
```
lakehouse (Delta, Spark)          serving                         consumers
gold.meeting_reaction  ─┐                                   ┌─ HTTP API (FastAPI)  → dashboards, scripts
gold.meeting_stance    ─┼─ ecblab serve build ─► DuckDB ─► Store ─┤
silver.sentence_align. ─┤   (snapshot, atomic)   file             └─ MCP server (7 tools) → Claude Code / Desktop,
silver.change_label    ─┘                                                                  `ecblab serve ask`
```

- **Snapshot, not Spark at request time.** A Spark session takes seconds to start and
  holds a JVM. The API reads a 5 MB DuckDB file built from the lake once per pipeline
  run: 1–12 ms per request. The lake stays the source of truth. The snapshot is rebuilt
  from it, never edited, written to a temp file and swapped in atomically, and it
  stores its build time and row counts (`/health`).
- **One query layer, two front doors.** `Store` holds every query. The FastAPI routes and
  the MCP tools are thin wrappers, so the API and the assistant can never disagree.
- **Read-only, in layers.** The free-form SQL tool, needed for questions the fixed
  routes miss, is guarded three ways: the DuckDB connection is `read_only` (the engine
  refuses writes), external access is off (no `read_csv('/etc/passwd')`, no
  httpfs/ATTACH), and only a single SELECT/WITH statement is accepted, capped at 200
  rows. Tests cover DELETE, COPY, CREATE, multi-statement and file-read attempts.
- **Caller errors are 400s with a reason.** An unknown date answers "no ECB statement on
  2022-07-20; nearest: 2022-07-21, …", so a person or the model can correct course.

## Interfaces
| | |
|---|---|
| `ecblab serve build` | lake → `data/serve/ecblab.duckdb` |
| `ecblab serve api` | `http://127.0.0.1:8000/docs`: `/health`, `/meetings`, `/meetings/{date}`, `/meetings/{date}/changes`, `/rank`, `/event-study`, `/schema`, `POST /sql` |
| `ecblab serve mcp` | stdio MCP server: `list_meetings`, `get_meeting`, `get_changes`, `rank_meetings`, `event_study_results`, `describe_tables`, `run_sql` |
| `ecblab serve ask "…"` | answer + the tool calls behind it |
| `ecblab serve eval` | question set → `docs/results/ask_eval.jsonl` |

## Assistant
`ecblab serve ask` runs Claude (Haiku) headless through the Claude Code CLI on a
subscription: no API key and no credits. Only the ecblab MCP server is connected.
Built-in tools (shell, files, web) are off, and only the seven `mcp__ecblab__*`
tools are allowed. Every answer is printed with the tool calls it made, so each
number can be traced to a query.

Example: *"Which three meetings had the most dovish stance_shift, and what did 2-year
OIS do at each?"* → `rank_meetings` then three `get_meeting` calls. The answer also
said that 2007-08-02 has no press-conference figure, instead of inventing one.

## Evaluation
14 questions whose expected answers are computed from the snapshot by SQL at eval time,
so the set does not go stale when data is rebuilt: lookups, rankings, counts,
aggregates, the event-study result, and 2 questions the data cannot answer (a Fed
decision, a future meeting) that must be declined.

| Model | Passed | Tool calls | API-equivalent cost |
|---|---|---|---|
| Haiku 5.5 | 14 / 14 | 1–5 per question | $0.016 for the set |

The first scoring said 13/14. The failing case was a checker bug: the answer
`financial_conditions` was right, but the checker expected "financial conditions".
The checker was fixed (with a test) and the stored answers were rescored, not re-asked.
Both lines are in the results file.

## Limits
- 14 questions is a smoke test, not a benchmark. Every case has one clear answer,
  while real questions ("was this meeting a surprise?") need judgement the set does
  not test.
- The API has no authentication. It binds to 127.0.0.1 and is meant for local or
  behind-gateway use. On Databricks the same `Store` could sit behind a serving
  endpoint with workspace auth.
