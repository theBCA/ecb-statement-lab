# Phase 4: Data quality as contracts

## Goal
Replace the hand-written checks with one declarative **contract per table**: what
the table promises (schema plus checks), how serious each breach is, and why each
exception is allowed. Every run is stored, so quality has a history.

## How it works
```
src/ecblab/quality/contracts/silver.statements.toml   ← one file per table (15)
src/ecblab/quality/engine.py                          ← reads them, runs them, stores results
ops.dq_results                                         ← append-only history, one row per check per run
```

A contract (excerpt):
```toml
table = "silver.market_daily"

[columns]
series = { type = "string", nullable = false }
value  = { type = "double" }

[[checks]]
name = "yields in a plausible range (%)"
range = { column = "value", min = -2.0, max = 15.0, where = "series LIKE 'ea_aaa%'" }

[[checks]]
name = "every series is fresh (latest observation within 7 days)"
severity = "warn"
freshness = { column = "obs_date", max_age_days = 7, group_by = "series" }

[volume]
max_drop_pct = 5
```

### Check kinds
| Kind | What it catches |
|---|---|
| schema | missing column or type change → **error** (consumers break); new column → warn |
| not_null | from `nullable = false` in the schema |
| unique | grain violations |
| accepted_values / range | values outside the domain (unknown window, EUR/USD at 12) |
| references | orphan foreign keys |
| fail_when | any row-level rule, with optional documented `allow` exceptions |
| sql | anything set-based: conservation, SCD2 overlaps, gaps; uses `{{ this }}` and `{{ ref() }}` |
| freshness | stale sources |
| volume | row count vs the **last stored run**. Bronze: any drop is an error (append-only); Silver/Gold: >5 % drop warns |

### Severity
`error` fails the build (exit 1, the Databricks job turns red). `warn` is stored
and printed, but the build goes through. This avoids two failure modes: ignoring
problems, and blocking the pipeline on every curiosity (alert fatigue).

### Contracts are validated when loaded
A check with two kinds, no name, an unknown severity, or an `allow` without an
`allow_reason` is rejected before anything runs.

## What the contracts found (first run, 90 checks)
1. **2007-08-02: the "statement" is 1,595 characters.** Not a parser bug.
   Trichet gave a short informal introduction ("Let me just say a few words…")
   at the start of the August 2007 turmoil. Recorded as an `allow` with its
   reason. **For phase 5 this matters:** a diff against this meeting compares a
   full statement with a few remarks, so it gets flagged.
2. **EA-MPD exact zeros: 41 % for OIS_SW (press release), 34 % (conference), 32 % for DE3M.**
   The phase-3 suspicion is now measured. These are probably "not quoted" rather than "no move".
   They stay as a warning until checked against the paper; the main outcome is OIS_2Y, which is not affected.
3. **The test fixture used made-up series names** (`yc`, `fx`). `dim_instrument`
   could not classify them, and `asset_class` (nullable = false) caught it. The
   fixture now uses the real names.
4. Tuning: "sentence shorter than 15 characters" fired on legitimate lines
   ("Other business", "Thank you."). Lowered to 10. Thresholds are part of the contract and get reviewed like code.

## Querying the history
```sql
-- latest run: what failed or warned
SELECT table, check, severity, detail
FROM ecblab.ops.dq_results
WHERE run_id = (SELECT max_by(run_id, run_at) FROM ecblab.ops.dq_results)
  AND NOT passed;

-- a table's row count over time (the volume signal)
SELECT run_at, row_count FROM ecblab.ops.dq_results
WHERE table = 'silver.statement_sentences' AND check = 'schema matches contract'
ORDER BY run_at;
```

## Why not Great Expectations / DLT expectations / dbt tests?
- They solve the same problem. The engine here is about 250 lines, so every concept is visible.
- The contract format maps one-to-one onto them:
  - `fail_when` ≈ a DLT `expect_or_fail`
  - `unique` / `references` ≈ dbt tests
- In a team, I would use the platform tool (on Databricks: DLT expectations or
  Lakehouse Monitoring) and keep the contracts as the spec.

## Interview talking points
- **Data contract:** the producer states the schema and the guarantees; consumers rely on them. Breaking changes fail loudly.
- **Severity design:** error versus warn, and documented exceptions instead of silently deleting rows.
- **Volume anomalies need history.** That is why the results are stored as a table and not just printed.
- **Tests vs checks:** tests verify the code on fixtures; checks verify the data on every run. Both found real issues here.
