# Phase 9: CI/CD, Asset Bundles, Terraform

## Who owns what
| Layer | Tool | Files |
|---|---|---|
| Unity Catalog objects: catalog, 5 schemas, landing volume, read grants | Terraform | `infra/terraform/` |
| Code and jobs: the wheel, the pipeline job, schedule, retries, alerts | Databricks Asset Bundle | `databricks.yml`, `resources/` |
| Checks on every change | GitHub Actions `ci` | `.github/workflows/ci.yml` |
| Deploys | GitHub Actions `deploy` (manual) | `.github/workflows/deploy.yml` |

The split follows lifecycles. A catalog is created once and must never be dropped
by a code deploy. Jobs change with every commit. Terraform owns the first, the
bundle the second, so deleting a job definition can never delete data.

## CI (`ci.yml`, every push and PR)
- **lint:** ruff (pyflakes, import order, bugbear, pyupgrade, simplify).
- **test:** Python 3.13, Java 21 and the full pytest suite, including the local
  Spark + Delta tests. Ivy is cached so the Delta jars are not re-downloaded on
  every run.
- **infra:** `terraform fmt -check`, `init -backend=false`, `validate`. This is a
  static check, with no credentials and no workspace.

No secret is used by CI, so pull requests from forks run safely.

## Bundle (`databricks.yml`)
- **Artifact:** the `ecblab` wheel, built by the bundle.
- **Job `ecblab-pipeline`:** two serverless tasks running the same CLI used locally.
  - `lake_build` builds bronze → silver → gold, then runs all data contracts. An
    error-level check exits non-zero, so the task fails and later tasks never run
    on bad data. One retry covers transient failures.
  - `study` reruns the phase 7 event study and writes the JSON to the volume.
- **Schedule:** Fridays 07:00 Berlin. ECB statements come out on meeting Thursdays.
- **Targets:**
  - `dev` (development mode): names get a `[dev <user>]` prefix and the schedule
    is paused automatically, so a sandbox never runs on a timer.
  - `prod`: a shared root path and explicit permissions.
- **Not in the job, on purpose:** ingestion (the landing zone is filled where the
  downloads run, then mirrored with `ecblab dbx upload`) and LLM labelling (it
  runs on a subscription CLI, not a workspace API key).

## Terraform (`infra/terraform`)
- `databricks_catalog`, `databricks_schema` (for_each over raw/bronze/silver/gold/ops)
  and `databricks_volume` (managed landing volume).
- Optional `databricks_grants`: a readers group gets `USE_CATALOG` and gold
  `USE_SCHEMA` + `SELECT`, and nothing on bronze or silver. The portfolio team
  sees the marts, not the internals.
- **Import blocks:** these objects already existed (created in phase 2 with the
  Python SDK). `import {}` blocks adopt them into state without recreating
  anything.
- **The first plan caught a data-loss bug.** Terraform wanted to *replace* the catalog,
  because the live catalog reports a default `storage_root` that the config does not set,
  and that field forces replacement. Replace means drop and create: every table gone.
  The fix is `ignore_changes = [storage_root]`, plus `prevent_destroy` on the catalog and
  the volume so no future plan can delete them. After the fix: **7 to import, 0 to add,
  7 to change (comments only), 0 to destroy.**
- State is local and gitignored for this one-person project. A team would use a
  remote locked backend. The provider lock file is committed so every run uses the
  same provider build.

## Deploy (`deploy.yml`)
- Manual trigger, choosing the target and whether to run the job afterwards.
- Auth is OAuth machine-to-machine for a service principal (`DATABRICKS_CLIENT_ID`
  / `_SECRET` as repository secrets). There is no personal token.
- Each target is a GitHub environment, so `prod` can require a reviewer.

## Tooling note
On this Mac, Homebrew could not install the Databricks CLI or Terraform: the
Command Line Tools did not support macOS 27 yet. Both were downloaded from the
vendors' release pages, and their SHA-256 sums were checked against the published
checksum files before installing to `~/.local/bin`.

## First deployment (2026-12-20)
- **Terraform apply:** 7 imported, 0 added, 7 changed (comments), 0 destroyed. A fresh
  `plan -detailed-exitcode` then exits 0: config and workspace agree.
- **Bundle deploy (dev):** wheel built and uploaded, job `[dev] ecblab-pipeline` created,
  schedule paused by development mode.
- **Bundle run:** SUCCESS in 4.0 min on serverless (`lake_build` 3.6 min, `study` 0.4 min).
  - silver.change_label: 23,204 rows; gold.meeting_stance: 281 rows, the same as local.
  - Contracts: 122 checks, 121 passed, 1 known warning, 0 failures. Local runs have 123:
    the volume check compares a row count with the previous run, and change_label had
    no previous run on Databricks. It appears from the second run on.
  - The event study on Databricks reproduces the local numbers exactly (H1 coef 5.622,
    p 0.017; OOS R² +0.011).
- Before the run, the phase 6 label file was copied into the landing volume
  (`databricks fs cp`). Without it, silver.change_label would not exist and gold
  would fail its contracts.
