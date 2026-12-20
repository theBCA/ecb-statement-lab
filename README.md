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
| 4 | Data contracts per table (15), severities, stored history, volume checks | done |
| 5 | Statement diff: DP sentence alignment, word-level changes, text features | done |
| 6 | LLM labelling with a gold set and measured accuracy | next |
| 7 | Event study, baselines, out-of-sample | |
| 8 | API + agent | |
| 9 | CI/CD, Asset Bundles, Terraform | |

Design notes per phase: [`docs/notes/`](docs/notes/).

## Run
```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ecblab ingest all --from 1999    # ~7 min first time, seconds after

# Lakehouse (needs Java 17/21, see .envrc.example)
.venv/bin/pip install -e ".[dev,spark]"
.venv/bin/ecblab lake build                 # Bronze + Silver + Gold + 104 contract checks
.venv/bin/ecblab lake check                 # contracts only, results stored in ops.dq_results

# Databricks (OAuth in the browser; host in .envrc.example)
.venv/bin/pip install -e ".[databricks]"
.venv/bin/ecblab dbx setup && .venv/bin/ecblab dbx upload && .venv/bin/ecblab dbx run
```

## Data sources
- ECB monetary policy statements, ecb.europa.eu
- ECB Data Portal: euro area AAA yield curve (2y, 10y), EUR/USD reference rate
- EA-MPD (Altavilla et al. 2019): intraday price changes around ECB announcements
