"""Discover and download ECB monetary policy statements.

The statement URLs cannot be built from the date alone: since ~2016 they carry
a content hash (ecb.is240125~db0f145c32.en.html). So we discover them from the
per-year index fragment the ECB site itself loads, then download each English
page into the landing zone.

Two URL formats exist and both must be matched:
    .../1999/html/is990107.en.html
    .../2024/html/ecb.is240125~db0f145c32.en.html
The index also lists every EU language (.de.html, .fr.html ...); we keep .en only.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

import httpx

from ecblab.http import PoliteClient
from ecblab.landing import LandingZone

log = logging.getLogger(__name__)

BASE_URL = "https://www.ecb.europa.eu"
SOURCE = "ecb_statements"
INDEX_PATH = "/press/press_conference/monetary-policy-statement/{year}/html/index_include.en.html"
LINK_RE = re.compile(
    r"/press/press_conference/monetary-policy-statement/(?P<year>\d{4})/html/"
    r"(?:ecb\.)?is(?P<yymmdd>\d{6})(?:~[0-9a-f]+)?\.en\.html"
)
MIN_STATEMENT_BYTES = 5_000  # a real statement page is ~100 KB; less means an error page


@dataclass(frozen=True, order=True)
class StatementLink:
    meeting_date: date
    url: str


@dataclass
class IngestReport:
    fetched: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        return f"fetched={len(self.fetched)} skipped={len(self.skipped)} failed={len(self.failed)}"


def parse_index(html: str) -> list[StatementLink]:
    """Extract English statement links from one year's index fragment.

    The same link appears several times on the page, so we de-duplicate by date.
    Two *different* URLs for one date would mean we misunderstand the site: we
    keep the first and log it rather than guess silently.
    """
    by_date: dict[date, str] = {}
    for m in LINK_RE.finditer(html):
        d = _parse_yymmdd(m["yymmdd"])
        if d.year != int(m["year"]):
            log.warning("link year %s disagrees with file date %s: %s", m["year"], d, m[0])
        url = BASE_URL + m[0]
        if d in by_date and by_date[d] != url:
            log.warning("two statements for %s: %s and %s (keeping the first)", d, by_date[d], url)
            continue
        by_date.setdefault(d, url)
    return sorted(StatementLink(d, u) for d, u in by_date.items())


def discover(client: PoliteClient, years: Iterable[int]) -> list[StatementLink]:
    links: list[StatementLink] = []
    for year in years:
        html = client.get(BASE_URL + INDEX_PATH.format(year=year)).text
        found = parse_index(html)
        log.info("%d: %d statements", year, len(found))
        links.extend(found)
    return sorted(links)


def ingest_statements(
    client: PoliteClient,
    zone: LandingZone,
    years: Iterable[int],
    *,
    force: bool = False,
) -> IngestReport:
    report = IngestReport()
    for link in discover(client, years):
        key = link.meeting_date.isoformat()
        if not force and zone.has(SOURCE, key):
            report.skipped.append(key)
            continue
        try:
            response = client.get(link.url)
            _validate(response)
        except (httpx.HTTPError, ValueError) as exc:
            # One bad page must not stop the other 300; it is reported instead.
            log.error("failed %s: %s", link.url, exc)
            report.failed[key] = str(exc)
            continue
        zone.write(SOURCE, key, link.url, response.content, ".html")
        report.fetched.append(key)
    return report


def _validate(response: httpx.Response) -> None:
    ctype = response.headers.get("content-type", "")
    if "html" not in ctype:
        raise ValueError(f"expected HTML, got {ctype!r}")
    if len(response.content) < MIN_STATEMENT_BYTES:
        raise ValueError(f"suspiciously small page: {len(response.content)} bytes")


def _parse_yymmdd(s: str) -> date:
    yy, mm, dd = int(s[:2]), int(s[2:4]), int(s[4:])
    # The euro started in 1999, so 99 -> 1999 and 00..98 -> 20xx.
    return date(1900 + yy if yy >= 99 else 2000 + yy, mm, dd)
