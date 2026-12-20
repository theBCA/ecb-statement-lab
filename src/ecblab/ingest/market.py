"""Download daily market series from the ECB Data Portal (SDMX REST API, CSV).

Incremental strategy: one landing file per (series, calendar year).
- A *closed* year (before the current one) never changes, so once landed it is
  skipped forever.
- The *open* year (the current one) is re-fetched on every run to pick up new
  days and revisions.
This keeps a daily run to a handful of small requests instead of 20 years of data.

Series (all daily, business days):
- ea_aaa_2y / ea_aaa_10y: euro area AAA government yield curve, spot rate.
  Published from 2004-09-06. The 2y point is the one most sensitive to the
  expected policy path, so it is our main target; 10y adds the term-premium view.
- eurusd: ECB reference rate (USD per EUR).

TODO(phase 7): check each series' observation time against the announcement
time. A price fixed before the statement is out cannot react to it on that day.
"""
from __future__ import annotations

import csv
import io
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

import httpx

from ecblab.http import PoliteClient
from ecblab.ingest.statements import IngestReport
from ecblab.landing import LandingZone

log = logging.getLogger(__name__)

API_URL = "https://data-api.ecb.europa.eu/service/data/{flow}/{key}"
SOURCE = "ecb_market"
REQUIRED_COLUMNS = {"KEY", "TIME_PERIOD", "OBS_VALUE"}
MISSING_STATUS = frozenset({"H", "L", "M", "Q"})
# Measured 2026-12-20: a one-year window takes 12-40 s (the server filters
# slowly), the whole series ~3.5 s. Keep yearly partitions, allow slow replies.
# TODO(phase 2): switch to SDMX `updatedAfter` for true change-data capture.
API_TIMEOUT = 120.0


@dataclass(frozen=True)
class CsvStats:
    values: int
    missing: int


@dataclass(frozen=True)
class Series:
    name: str
    flow: str
    key: str
    first_year: int


SERIES: tuple[Series, ...] = (
    Series("ea_aaa_2y", "YC", "B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y", 2004),
    Series("ea_aaa_10y", "YC", "B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y", 2004),
    Series("eurusd", "EXR", "D.USD.EUR.SP00.A", 1999),
)


def ingest_market(
    client: PoliteClient,
    zone: LandingZone,
    years: Iterable[int],
    *,
    today: date | None = None,
    series: Iterable[Series] = SERIES,
    force: bool = False,
) -> IngestReport:
    today = today or date.today()
    years = sorted(set(years))
    report = IngestReport()
    for s in series:
        for year in years:
            if year < s.first_year or year > today.year:
                continue
            key = f"{s.name}/{year}"
            is_closed = year < today.year
            if is_closed and not force and zone.has(SOURCE, key):
                report.skipped.append(key)
                continue
            url = API_URL.format(flow=s.flow, key=s.key)
            params = {"format": "csvdata", "startPeriod": f"{year}-01-01", "endPeriod": f"{year}-12-31"}
            try:
                response = client.get(url, params=params, timeout=API_TIMEOUT)
                stats = validate_csv(response.content)
            except (httpx.HTTPError, ValueError) as exc:
                log.error("failed %s: %s", key, exc)
                report.failed[key] = str(exc)
                continue
            zone.write(SOURCE, key, str(response.request.url), response.content, ".csv")
            log.info("%s: %d values, %d marked missing", key, stats.values, stats.missing)
            report.fetched.append(key)
    return report


def validate_csv(content: bytes) -> CsvStats:
    """Check the payload is the CSV we expect; return row counts.

    Catches the silent failure modes: an HTML error page served with 200, a
    renamed column, an empty body, a value missing without a reason.

    An empty OBS_VALUE is legitimate only when OBS_STATUS says why (SDMX code
    list: H = holiday/weekend, L/M/Q = missing for another stated reason).
    An empty value with status A ("normal") is a broken file.
    """
    text = content.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    absent = REQUIRED_COLUMNS - set(reader.fieldnames or ())
    if absent:
        raise ValueError(f"CSV is missing columns {sorted(absent)}")
    values = missing = 0
    for line, row in enumerate(reader, start=2):
        try:
            date.fromisoformat(row["TIME_PERIOD"])
            if row["OBS_VALUE"] == "":
                status = row.get("OBS_STATUS", "")
                if status not in MISSING_STATUS:
                    raise ValueError(f"empty value with status {status!r}")
                missing += 1
            else:
                float(row["OBS_VALUE"])
                values += 1
        except ValueError as exc:
            raise ValueError(f"bad row {line}: {exc}") from exc
    if values == 0:
        raise ValueError("CSV has no observations")
    return CsvStats(values=values, missing=missing)
