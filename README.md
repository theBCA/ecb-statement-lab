# ecb-statement-lab

**Question:** when the ECB changes the wording of its monetary policy statement,
does the *change* tell us how euro rates react that day, better than the rate
decision itself or a whole-text sentiment score?

This is a research pipeline, not a chatbot. LLMs are one measured component;
every claim is checked against market data.

## Status
| Phase | What | State |
|---|---|---|
| 1 | Ingestion: statements, market series, EA-MPD into a raw landing zone | done |
| 2 | Lakehouse: Delta Bronze + Silver, local Spark and Databricks serverless | done |
| 3 | Gold star schema in SQL (SCD2 windows, as-of joins, analysis mart), 21 checks | done |
| 4 | Data contracts per table, severities, stored history, volume checks | done |
| 5 | Statement diff: DP sentence alignment, word-level changes, text features | done |
| 6 | LLM labelling of 23k changes, measured on human-labelled ECB sentences (κ 0.52), zero API cost | done |
| 7 | Event study: wording direction explains the 2y OIS move beyond the decision (p 0.017, pre-2011 driven); amount of change does not | done |
| 8 | Serving: DuckDB snapshot, FastAPI, MCP server; Claude assistant over the tools (14/14 on a computed question set) | done |
| 9 | CI (lint, tests, Terraform checks), Databricks Asset Bundle job (deployed, serverless run 4 min, results match local), Terraform-managed Unity Catalog | done |
| + | Pre-registered 2026 holdout (9 unseen meetings, predictions pushed before outcomes): daily test consistent, not significant; intraday test pending EA-MPD | running |
| + | Press-conference Q&A: 40k ECB answer sentences labelled; pre-registered test **not confirmed** (no post-2011 effect, out-of-sample worse) — [note 11](docs/notes/11-qa-stance.md) | done |
| + | Long end of the curve (DE/OIS 5y, 10y): pre-registered, **not confirmed** — the post-2011 gap is the measure, not the maturity — [note 12](docs/notes/12-longer-maturities.md) | done |

Design notes per phase: [`docs/notes/`](docs/notes/).

## Run
```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ecblab ingest all --from 1999    # ~7 min first time, seconds after

# Lakehouse (needs Java 17/21, see .envrc.example)
.venv/bin/pip install -e ".[dev,spark]"
.venv/bin/ecblab lake build                 # Bronze + Silver + Gold + 123 contract checks
.venv/bin/ecblab lake check                 # contracts only, results stored in ops.dq_results

# LLM labelling (Claude subscription via the Claude Code CLI; --backend api for Console credits)
.venv/bin/pip install -e ".[dev,spark,llm]"
.venv/bin/ecblab llm eval --split val      # accuracy on human-labelled ECB sentences
.venv/bin/ecblab llm export && .venv/bin/ecblab llm label && .venv/bin/ecblab llm load

# Event study (phase 7)
.venv/bin/pip install -e ".[analysis]"
.venv/bin/ecblab study                      # -> docs/results/event_study.json

# Serving + assistant (phase 8)
.venv/bin/pip install -e ".[serve]"
.venv/bin/ecblab serve build                # lake -> data/serve/ecblab.duckdb
.venv/bin/ecblab serve api                  # http://127.0.0.1:8000/docs
.venv/bin/ecblab serve ask "Which meetings moved 2-year OIS the most?"

# Databricks (OAuth in the browser; host in .envrc.example)
.venv/bin/pip install -e ".[databricks]"
.venv/bin/ecblab dbx setup && .venv/bin/ecblab dbx upload && .venv/bin/ecblab dbx run
```

## Data sources
- ECB monetary policy statements, ecb.europa.eu
- ECB Data Portal: euro area AAA yield curve (2y, 10y), EUR/USD reference rate
- EA-MPD (Altavilla et al. 2019): intraday price changes around ECB announcements
- Evaluation only, downloaded not committed: gtfintechlab/european_central_bank
  (Shah, Sukhani, Pardawala et al. 2025), human stance labels, CC BY-NC-SA 4.0.
  The author did not hand-label: accuracy claims rest on these published labels.
