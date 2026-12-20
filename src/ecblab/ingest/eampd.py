"""Download the Euro Area Monetary Policy event-study Database (EA-MPD).

One xlsx, updated a few times a year by the ECB. It holds intraday price changes
around each monetary policy announcement (see docs/notes/00-prior-work.md).

Idempotency here is *content-addressed*: the landing key contains the file's
sha256. We download every run (it is ~370 KB), but a new landing file appears
only when the ECB actually publishes a new version. Every version stays, so a
result can always be traced back to the exact dataset release it used.
"""
from __future__ import annotations

import hashlib
import io
import logging

import httpx
import openpyxl

from ecblab.http import PoliteClient
from ecblab.ingest.statements import IngestReport
from ecblab.landing import LandingZone

log = logging.getLogger(__name__)

URL = "https://www.ecb.europa.eu/pub/pdf/annex/Dataset_EA-MPD.xlsx"
SOURCE = "ecb_eampd"
WINDOW_SHEETS = ("Press Release Window", "Press Conference Window", "Monetary Event Window")


def ingest_eampd(client: PoliteClient, zone: LandingZone, *, force: bool = False) -> IngestReport:
    report = IngestReport()
    try:
        response = client.get(URL, timeout=120.0)
        validate_xlsx(response.content)
    except (httpx.HTTPError, ValueError) as exc:
        log.error("failed EA-MPD: %s", exc)
        report.failed["eampd"] = str(exc)
        return report

    key = f"Dataset_EA-MPD/{hashlib.sha256(response.content).hexdigest()[:16]}"
    if not force and zone.has(SOURCE, key):
        report.skipped.append(key)
    else:
        zone.write(SOURCE, key, URL, response.content, ".xlsx")
        report.fetched.append(key)
    return report


def validate_xlsx(content: bytes) -> None:
    if not content.startswith(b"PK"):  # xlsx is a zip archive
        raise ValueError("not an xlsx file (no zip signature)")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    except Exception as exc:  # openpyxl raises many types for corrupt files
        raise ValueError(f"unreadable xlsx: {exc}") from exc
    missing = set(WINDOW_SHEETS) - set(wb.sheetnames)
    if missing:
        raise ValueError(f"EA-MPD layout changed, missing sheets {sorted(missing)}")
