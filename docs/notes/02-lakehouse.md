# Phase 2: Lakehouse (Bronze and Silver)

## Goal
Turn the landing zone into typed, de-duplicated, parsed Delta tables, with the
same code running on a laptop (local Spark + Delta) and on Databricks (Unity Catalog).

## Tables
| Layer | Table | Grain | Key | Rows (2026-12-20) |
|---|---|---|---|---|
| bronze | statements_raw | one landed page version | source_sha256 | 289 |
| bronze | market_raw | one CSV row of one landed file | source_sha256, sdmx_key, time_period | 18,619 |
| bronze | eampd_raw | one cell of one dataset release, long format | source_sha256, sheet, row_num, instrument | 42,525 |
| silver | statements | one meeting page (latest version) | meeting_date | 289 |
| silver | statement_sentences | one sentence of the prepared statement | sentence_id | 17,491 |
| silver | market_daily | series × business day (latest value) | series, obs_date | 18,619 |
| silver | eampd_windows | event × window × instrument (latest release) | event_date, window, instrument | 42,525 |

## Design decisions
1. **One code path, two platforms.** `Lake` hides the difference: Delta paths
   locally, `<catalog>.<layer>.<table>` in Unity Catalog. `get_spark()` returns
   the platform's session on Databricks and a configured local one elsewhere.
2. **Bronze is append-only and idempotent.** Delta `MERGE ... WHEN NOT MATCHED
   INSERT` on a natural key. Re-running inserts 0 rows (tested).
3. **Bronze keeps strings, Silver types.** A cast failure in Bronze would lose
   data. In Silver it surfaces as a loud error or a check failure.
4. **Silver is a full rebuild.** MBs of data; a parser fix applies to all
   history by re-running. Deterministic: same Bronze, same Silver.
5. **Pure-Python parsing, called from a Spark UDF.** The parser has no Spark
   dependency, so it is unit-tested in milliseconds. A page that fails to parse
   becomes a row with `parse_error`, not a dead job.
6. **Write, then read back instead of `.cache()`.** The parsed statements feed
   two tables. Caching would avoid running the UDF twice, but Databricks
   serverless compute does not support `cache()`.
7. **Flag, don't delete.** Non-policy events (stress test results, hearings) stay in
   `statements` with `is_policy_meeting = false`. Greetings stay in
   `statement_sentences` with `is_boilerplate = true`. Analysis filters; storage keeps.
8. **Two sources cross-check each other.** The EA-MPD calendar defines what a
   policy meeting is. Every page where the parser found no statement/Q&A boundary turned
   out to be a non-policy event. No parser rule alone could have shown that.

## What broke, and what it taught
| Symptom | Cause | Fix | Lesson |
|---|---|---|---|
| Java gateway exits | Java 24 removed `Subject.getSubject`; Hadoop still calls it | openjdk@21 | Spark 4 supports Java 17/21 only |
| Driver cannot bind | hostname does not resolve to a local address | bind to 127.0.0.1 | |
| Manifest reads 0 rows | Hadoop treats `_`/`.` files as hidden | rename to `manifest.jsonl` | Spark's own `_SUCCESS` and `_delta_log` rely on this rule |
| Worker Python 3.15 vs driver 3.13 | workers start `python3` from PATH | `PYSPARK_PYTHON = sys.executable` | |
| `'H'` cannot be cast to DATE | multi-file CSV read applies the first header **by position**; YC and EXR order columns differently | read per series, `unionByName` | Bronze accepted the shifted rows silently. Silver's strict typing caught it. Bronze was rebuilt from landing, which is why landing exists |
| 2022+ headings all NULL | topic headings are `h2`, assumed to be the speaker line only | any `h2` after the speaker line is a topic | Check assumptions against a sample from every era |
| Host governor's welcome speech inside the statement | meetings outside Frankfurt open with a guest address | split off at "the floor is yours" | Key on the semantic signal, not on the markup |

## Parser coverage (real archive)
Boundary found for **every** policy meeting: 248 by closing sentence, 24 by Q&A
section, 1 by first question. The 6 pages with no boundary are all non-policy events.

## Sanity check: 25 January 2024
German 2y yield: press-release window −2.7 bp, press-conference window −7.05 bp,
whole event −9.75 bp. The daily AAA 2y fell 6.8 bp the same day. Most of the
reaction came while the statement was read and questioned, which is the premise of the project.

## Running it
```bash
export JAVA_HOME="$(brew --prefix openjdk@21)/libexec/openjdk.jdk/Contents/Home"
.venv/bin/ecblab lake build            # bronze + silver + checks, ~12 s
.venv/bin/pytest                        # 40 tests incl. Spark end-to-end
```

## On Databricks (Free Edition, serverless)
Done 2026-12-20 with the Databricks Python SDK (`ecblab dbx ...`):
1. `dbx whoami`: OAuth in the browser, no token stored.
2. `dbx setup`: schemas `raw/bronze/silver/gold` and volume `/Volumes/ecblab/raw/landing`.
   The catalog itself had to be created in the UI: on Default Storage the API
   refuses ("Metastore storage root URL does not exist").
3. `dbx upload`: 367 files the first time (76 s); a rerun sends only the 3 changed manifests.
4. `dbx run`: builds a wheel, uploads it under a content-hash path, submits a
   serverless `python_wheel_task` that runs `ecblab lake build --catalog ecblab`.

**Result: the same row counts as local** (289 / 17,491 / 18,619 / 42,525), and all
9 checks passed. The first run succeeded. One code path, two platforms.

Gotchas:
- Homebrew refuses third-party taps while the Command Line Tools do not support
  the macOS version, which is why we used the SDK instead of the CLI.
- "Already exists" comes back as `BadRequest` for schemas. List first, then create.
- Databricks ignores a wheel entry point's return value, so a failed check
  would show green. The `run()` entry point calls `sys.exit(code)` on failure.
- No `sparkContext` on serverless (Spark Connect); `get_spark()` never touches it there.

Deployment with Asset Bundles and a scheduled job is phase 9.

## Interview talking points
- "Why Bronze *and* a landing zone?" The CSV column-shift bug: Bronze was
  wrong, landing was right, and Bronze was rebuilt in seconds.
- "How do you know your parser works?" Coverage per rule, plus an independent
  calendar. Every unparsed page was explained.
- "Spark gotchas you have hit?" Positional multi-file CSV headers, hidden `_`
  files, Java version support, and serverless not supporting `cache()`.
