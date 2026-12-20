"""Databricks setup and deployment through the official Python SDK.

Why the SDK and not the CLI? Everything here becomes versioned, reviewable
code that does the same thing every time (the CLI clicks are not). Phase 9
replaces the job part with Databricks Asset Bundles.

Auth is OAuth user-to-machine ("external-browser"): a browser window asks you
to approve once; the SDK caches a short-lived token. No personal access token
or password is stored in the repo or in a config file.

    ecblab dbx whoami
    ecblab dbx setup        # catalog, schemas, landing volume (idempotent)
    ecblab dbx upload       # data/landing -> /Volumes/<catalog>/raw/landing (only new/changed files)
    ecblab dbx run          # build wheel, upload, run the lake build as a serverless job
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound
from databricks.sdk.service import catalog as uc
from databricks.sdk.service import compute, jobs

log = logging.getLogger(__name__)

DEFAULT_CATALOG = "ecblab"
SCHEMAS = ("raw", "bronze", "silver", "gold", "ops")
VOLUME = ("raw", "landing")  # schema, volume
JOB_NAME = "ecblab-lake-build"


def client(host: str | None = None) -> WorkspaceClient:
    host = host or os.environ.get("DATABRICKS_HOST")
    if not host:
        raise SystemExit("set DATABRICKS_HOST (see .envrc.example) or pass --host")
    return WorkspaceClient(host=host, auth_type="external-browser")


def volume_root(catalog: str) -> str:
    return f"/Volumes/{catalog}/{VOLUME[0]}/{VOLUME[1]}"


def setup(w: WorkspaceClient, catalog: str) -> list[str]:
    """Create what is missing; leave what exists. Safe to run any number of times."""
    done: list[str] = []
    try:
        w.catalogs.get(catalog)
    except NotFound:
        w.catalogs.create(name=catalog, comment="ECB statement lab")
        done.append(f"catalog {catalog}")
    # Look before creating: the API reports "already exists" as BadRequest for
    # schemas, so relying on the exception type is fragile.
    existing = {s.name for s in w.schemas.list(catalog_name=catalog)}
    for schema in SCHEMAS:
        if schema not in existing:
            w.schemas.create(name=schema, catalog_name=catalog)
            done.append(f"schema {catalog}.{schema}")
    volumes = {v.name for v in w.volumes.list(catalog_name=catalog, schema_name=VOLUME[0])}
    if VOLUME[1] not in volumes:
        w.volumes.create(catalog_name=catalog, schema_name=VOLUME[0], name=VOLUME[1],
                         volume_type=uc.VolumeType.MANAGED)
        done.append(f"volume {volume_root(catalog)}")
    return done


def upload(w: WorkspaceClient, catalog: str, landing: Path) -> dict[str, int]:
    """Mirror the local landing zone into the volume.

    A file is uploaded only if it is missing remotely or its size differs: the
    landing files are immutable except the manifests and open-year partitions,
    which change size when they change. Manifests are always uploaded.
    """
    root = volume_root(catalog)
    remote: dict[str, int] = {}
    for d in _walk(w, root):
        remote[d.path] = d.file_size or 0
    sent = skipped = 0
    for f in sorted(p for p in landing.rglob("*") if p.is_file() and not p.name.startswith(".")):
        target = f"{root}/{f.relative_to(landing).as_posix()}"
        if f.name != "manifest.jsonl" and remote.get(target) == f.stat().st_size:
            skipped += 1
            continue
        with f.open("rb") as fh:
            w.files.upload(target, fh, overwrite=True)
        sent += 1
    return {"uploaded": sent, "unchanged": skipped}


def _walk(w: WorkspaceClient, path: str):
    try:
        entries = list(w.files.list_directory_contents(path))
    except NotFound:
        return
    for e in entries:
        if e.is_directory:
            yield from _walk(w, e.path)
        else:
            yield e


def build_wheel(project: Path) -> Path:
    dist = project / "dist"
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(dist), str(project)], check=True)
    return max(dist.glob("ecblab-*.whl"), key=lambda p: p.stat().st_mtime)


def run_build(w: WorkspaceClient, catalog: str, project: Path) -> jobs.Run:
    """Upload the package as a wheel and run `ecblab lake build` on serverless compute.

    The wheel name carries a content hash so the serverless environment never
    reuses a stale cached copy of an older build with the same version.
    """
    wheel = build_wheel(project)
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()[:10]
    remote_wheel = f"{volume_root(catalog)}/_artifacts/{digest}/{wheel.name}"
    with wheel.open("rb") as fh:
        w.files.upload(remote_wheel, fh, overwrite=True)

    env = jobs.JobEnvironment(
        environment_key="ecblab",
        spec=compute.Environment(environment_version="3", dependencies=[remote_wheel]),
    )
    task = jobs.SubmitTask(
        task_key="lake_build",
        environment_key="ecblab",
        python_wheel_task=jobs.PythonWheelTask(
            package_name="ecblab",
            entry_point="ecblab",
            parameters=["--landing", volume_root(catalog), "lake", "build", "--catalog", catalog],
        ),
    )
    log.info("submitting %s with %s", JOB_NAME, remote_wheel)
    waiter = w.jobs.submit(run_name=JOB_NAME, tasks=[task], environments=[env])
    log.info("run page: %s", w.jobs.get_run(waiter.run_id).run_page_url)
    return waiter.result()


def run_output(w: WorkspaceClient, run: jobs.Run) -> str:
    task = (run.tasks or [None])[0]
    if task is None:
        return ""
    out = w.jobs.get_run_output(task.run_id)
    parts = [out.logs or "", out.error or "", out.error_trace or ""]
    return "\n".join(p for p in parts if p)


def describe(run: jobs.Run) -> str:
    state = run.state
    return json.dumps({
        "result": state.result_state.value if state and state.result_state else None,
        "message": state.state_message if state else None,
        "url": run.run_page_url,
    })
