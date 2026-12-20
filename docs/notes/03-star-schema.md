# Phase 3: Gold star schema (SQL)

## Goal
A dimensional model on top of Silver that answers "how did market X react in
window Y to meeting Z", plus one wide analysis table for phases 6-7.

## Model
```
                 dim_date
                    │
 dim_president ── dim_meeting ── fact_market_reaction ── dim_window (SCD2)
   (SCD2)           │      (meeting × window × instrument)
                    │                 │
                    └── fact_daily_move ─── dim_instrument
                    (meeting × series, as-of join)

          meeting_reaction  ← analysis mart, one row per meeting
```

| Table | Grain | Rows | Technique it shows |
|---|---|---|---|
| dim_date | calendar day 1999–2030 | 11,688 | `sequence` + `explode` generates rows |
| dim_president | president term | 4 | SCD2 validity ranges, `9999-12-31` as open end |
| dim_window | window version | 6 | SCD2: EA-MPD changed minute windows in July 2022 |
| dim_instrument | instrument | 48 | attributes parsed from codes with `regexp_extract`; derived from data, not a hand-kept list |
| dim_meeting | policy event or statement page | 331 | `FULL OUTER JOIN` of two incomplete sources, range join to president, `LAG` |
| fact_market_reaction | meeting × window × instrument | 33,719 | SCD2 range join; NULLs are not facts |
| fact_daily_move | meeting × daily series | 774 | as-of join with `max_by`, 7-day look-back cap |
| meeting_reaction | policy meeting with a statement | 282 | long → wide pivot with conditional aggregation |

## The runner (a minimal dbt)
Each model is one `SELECT` in `src/ecblab/gold/models/*.sql`, referring to
other tables with `{{ ref('layer', 'table') }}`. The runner parses refs, orders
the models with `graphlib.TopologicalSorter` (it refuses cycles and unknown
refs), renders each ref per platform (``delta.`/path` `` locally,
`` `ecblab`.`silver`.`x` `` on Databricks), and writes Delta tables. The SQL
files ship inside the wheel, so the Databricks job runs the same files.

## Integrity checks (12, all passing)
Unique keys on every dimension and on the fact grain; no orphan keys from facts
to dimensions; **every EA-MPD observation matched exactly one window version**
(counts equal, so the SCD2 join neither drops nor duplicates rows); every
meeting has a president; the statement is chaired by the president of the day
or a vice-president.

## What the checks found
- **2003-09-04 was chaired by Vice-President Papademos**, not Duisenberg. The
  check had assumed the president always reads the statement. This is a fact, not a bug,
  so it became a column (`chaired_by_president`, 272 true / 1 false) and the check
  now allows a vice-president.
- The same page leaked "With *a* transcript of the questions…" into the
  statement: the boilerplate rule only knew "with *the* transcript". 26 lines removed.
- `dim_instrument` listed the daily series by hand. The end-to-end test's
  fixture series had no dimension row, and the orphan check caught it. Now derived
  from `silver.market_daily`.

## First look at the data (OIS 2y, mean absolute move, bp)
| President | Press release | Press conference |
|---|---|---|
| Duisenberg | 1.41 | 2.88 |
| Trichet | 0.75 | **3.66** |
| Draghi | 0.90 | 1.45 |
| Lagarde | **2.85** | 2.49 |

- Under Trichet the statement and Q&A moved the 2y rate about 5× more than the decision did.
- The largest conference-window moves are Trichet in 2008:
  - 2008-06-05: +19.4 bp. He signalled a hike in the conference.
  - 2008-07-03: −22.5 bp. The hike came, with a dovish tone.
- **Under Lagarde the press release moves markets more than the conference.**
  Since 2022 the release carries more guidance. This supports adding the *press release*
  text as a second, cleaner test (it has its own window).

## Open points
- The rate-decision baseline needs the policy rate itself (ECB Data Portal `FM`
  key interest rates); to be ingested in phase 7.
- Early EA-MPD rows carry 0.0 for some instruments. Is that "no move" or "not
  quoted"? Check against the paper before using pre-2002 OIS.

## Interview talking points
- "Design a star schema for X": state the grain first. SCD2 when definitions
  change over time; range joins; why NULL measurements are not facts.
- "How do you test a data model?" Uniqueness, referential integrity, and
  conservation (rows in = rows out across a join).
- "SQL you are comfortable with": window functions, as-of joins with
  `max_by`, conditional-aggregation pivots, generated calendars.
