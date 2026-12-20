# Phase 1: Ingestion

## Goal
Land every ECB monetary policy statement (1999 onwards) and the daily market
series we will measure them against, raw and untouched, in a way that is safe
to re-run every day.

## Sources
| Source | What | Access |
|---|---|---|
| ecb.europa.eu | Monetary policy statements, one per meeting | HTML; URLs discovered from the per-year `index_include.en.html` |
| ECB Data Portal (SDMX REST) | Euro area AAA yield curve 2y/10y (from 2004-09), EUR/USD reference rate | `data-api.ecb.europa.eu/service/data/{flow}/{key}?format=csvdata` |

Gotchas found while probing the sources:
- Two URL formats: `is990107.en.html` (old) and `ecb.is240125~db0f145c32.en.html`
  (new, content hash). URLs cannot be built from a date; they must be discovered.
- Index pages list every EU language; filter to `.en.html`.
- The yield curve series starts in September 2004; earlier years return nothing.

## Design decisions (and why)
1. **Landing zone before Bronze.** Raw bytes + manifest. Parsers will change;
   raw data must not. Re-parse, never re-download.
2. **Idempotent by default.** `has()` checks manifest *and* file. Re-running
   costs nothing and repairs only what is missing.
3. **Incremental by partition.** Market data is stored per (series, year).
   Closed years are immutable and skipped; the open year is refreshed.
4. **Atomic writes.** temp file -> fsync -> `os.replace`. No half files.
5. **Lineage.** Every file has url, sha256, size, fetched_at.
6. **Retry only what is transient.** 429/5xx/network: backoff (honour
   `Retry-After`). 404/403: fail fast.
7. **Validate before landing.** HTML error pages with status 200 and renamed CSV
   columns are the silent failures; both are rejected and reported.
8. **Failure isolation + honest exit code.** One bad page does not stop the
   run, but the run exits non-zero so the scheduler shows red.
9. **Testable by design.** `sleep` and `today` are injected; HTTP is mocked with
   respx. 16 tests, no network, < 0.1 s.

## What broke on the first real run (and what it taught)
First full run: 289 statements landed with 0 failures; market data had 17 of 74 partitions fail.
1. **Legitimate missing values.** EUR/USD on 2008-01-01 has an empty value with
   `OBS_STATUS=H` (holiday). The validator treated every empty value as broken.
   Fix: an empty value is accepted only with a stated missing-status code
   (H/L/M/Q); empty with `A` (normal) still fails. Missing rows are counted.
   Lesson: learn the source's own data model (SDMX code lists) before writing rules.
2. **Slow server-side filtering.** One year of the yield curve took 12-40 s and
   hit the 30 s timeout; the *whole* series came back in 3.5 s. Fix: a 120 s
   timeout for this API. Lesson: measure, don't assume "smaller request = faster".
   Proper fix later: SDMX `updatedAfter` (change-data capture).

Second run: statements 0 fetched / 289 skipped; market 20 fetched (17 repaired
+ 3 open-year) / 54 skipped; exit 0. Idempotency and incremental loading held on real data.

## Open questions for later phases
- Timing: **resolved by EA-MPD** (see 00-prior-work.md). Intraday windows
  become the main dependent variable; daily series are for robustness.
- The AAA curve is a model-fitted curve, not a traded Bund. Consider the
  Bundesbank Bund series as a robustness check.

## Interview talking points
- "Why not just write a loop with requests.get?" -> retries, idempotency,
  lineage, validation; what breaks at 3 a.m. and how you would know.
- "How do you make a daily job cheap?" -> partition by year, immutable closed
  partitions.
- "How do you test code that talks to the internet?" -> dependency injection
  plus HTTP mocking; the tests assert the backoff waits exactly.
