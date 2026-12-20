from datetime import date

import httpx
import pytest
import respx

from ecblab.http import PoliteClient
from ecblab.ingest import market, statements
from ecblab.landing import LandingZone

MPS = "/press/press_conference/monetary-policy-statement"
BIG_HTML = "<html><main>" + "x" * 10_000 + "</main></html>"
CSV_OK = "KEY,TIME_PERIOD,OBS_VALUE\nYC.X,2024-01-25,2.595\nYC.X,2024-01-26,2.587\n"


@pytest.fixture
def waits():
    return []


@pytest.fixture
def client(waits):
    # No throttle, fake sleep: tests run instantly and we can inspect the waits.
    c = PoliteClient(min_interval=0, sleep=waits.append)
    yield c
    c.close()


# ---------- parse_index ----------

def test_parse_index_handles_both_url_formats_and_filters_languages():
    html = f"""
      <a href="{MPS}/1999/html/is990107.en.html">old</a>
      <a href="{MPS}/1999/html/is990107.de.html">german</a>
      <a href="{MPS}/2024/html/ecb.is240125~db0f145c32.en.html">new</a>
      <a href="{MPS}/2024/html/ecb.is240125~db0f145c32.en.html">duplicate</a>
    """
    links = statements.parse_index(html)
    assert [link.meeting_date for link in links] == [date(1999, 1, 7), date(2024, 1, 25)]
    assert links[1].url.endswith("ecb.is240125~db0f145c32.en.html")


def test_parse_index_keeps_first_when_one_date_has_two_urls(caplog):
    html = f"{MPS}/2024/html/ecb.is240125~aaaa.en.html {MPS}/2024/html/ecb.is240125~bbbb.en.html"
    links = statements.parse_index(html)
    assert len(links) == 1 and "~aaaa" in links[0].url
    assert "two statements" in caplog.text


@pytest.mark.parametrize("raw, expected", [("990107", date(1999, 1, 7)), ("000203", date(2000, 2, 3)), ("261210", date(2026, 12, 10))])
def test_two_digit_year_pivot(raw, expected):
    assert statements._parse_yymmdd(raw) == expected


# ---------- PoliteClient ----------

@respx.mock
def test_retries_transient_errors_with_exponential_backoff(client, waits):
    route = respx.get("https://x.test/a").mock(side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200, text="ok")])
    assert client.get("https://x.test/a").text == "ok"
    assert route.call_count == 3
    assert waits == [1.0, 2.0]


@respx.mock
def test_does_not_retry_permanent_errors(client):
    route = respx.get("https://x.test/missing").mock(return_value=httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        client.get("https://x.test/missing")
    assert route.call_count == 1


@respx.mock
def test_honours_retry_after(client, waits):
    respx.get("https://x.test/a").mock(side_effect=[httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)])
    client.get("https://x.test/a")
    assert waits == [7.0]


@respx.mock
def test_gives_up_after_max_retries(waits):
    c = PoliteClient(min_interval=0, max_retries=2, sleep=waits.append)
    respx.get("https://x.test/a").mock(return_value=httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        c.get("https://x.test/a")
    assert len(waits) == 2


# ---------- LandingZone ----------

def test_landing_write_is_idempotent_and_detects_missing_files(tmp_path):
    zone = LandingZone(tmp_path)
    rec = zone.write("src", "k1", "https://u", b"hello", ".txt")
    assert zone.has("src", "k1")
    assert (tmp_path / rec.path).read_bytes() == b"hello"
    assert not list((tmp_path / "src").glob(".tmp-*")), "temp file left behind"

    (tmp_path / rec.path).unlink()
    assert not zone.has("src", "k1"), "manifest alone must not count as landed"


def test_manifest_latest_write_wins(tmp_path):
    zone = LandingZone(tmp_path)
    zone.write("src", "k", "u", b"v1", ".txt")
    zone.write("src", "k", "u", b"version2", ".txt")
    assert zone.manifest("src")["k"].size == len(b"version2")


# ---------- statements end to end ----------

@respx.mock
def test_ingest_statements_skips_on_rerun_and_isolates_failures(client, tmp_path):
    index = f'{MPS}/2024/html/ecb.is240125~aa.en.html {MPS}/2024/html/ecb.is240307~bb.en.html'
    respx.get(statements.BASE_URL + statements.INDEX_PATH.format(year=2024)).mock(return_value=httpx.Response(200, text=index))
    respx.get(f"{statements.BASE_URL}{MPS}/2024/html/ecb.is240125~aa.en.html").mock(
        return_value=httpx.Response(200, text=BIG_HTML, headers={"content-type": "text/html"}))
    respx.get(f"{statements.BASE_URL}{MPS}/2024/html/ecb.is240307~bb.en.html").mock(
        return_value=httpx.Response(200, text="<html>error</html>", headers={"content-type": "text/html"}))
    zone = LandingZone(tmp_path)

    first = statements.ingest_statements(client, zone, [2024])
    assert first.fetched == ["2024-01-25"]
    assert "2024-03-07" in first.failed  # too small -> rejected, not landed

    second = statements.ingest_statements(client, zone, [2024])
    assert second.skipped == ["2024-01-25"]
    assert second.fetched == []


# ---------- market ----------

def test_validate_csv_rejects_bad_payloads():
    assert market.validate_csv(CSV_OK.encode()) == market.CsvStats(values=2, missing=0)
    with pytest.raises(ValueError, match="missing columns"):
        market.validate_csv(b"<html>maintenance</html>")
    with pytest.raises(ValueError, match="no observations"):
        market.validate_csv(b"KEY,TIME_PERIOD,OBS_VALUE\n")
    with pytest.raises(ValueError, match="status 'A'"):
        market.validate_csv(b"KEY,TIME_PERIOD,OBS_VALUE,OBS_STATUS\nX,2024-01-25,,A\n")


def test_validate_csv_accepts_holidays_marked_missing():
    payload = b"KEY,TIME_PERIOD,OBS_VALUE,OBS_STATUS\nX,2008-01-01,,H\nX,2008-01-02,1.4688,A\n"
    assert market.validate_csv(payload) == market.CsvStats(values=1, missing=1)
    with pytest.raises(ValueError, match="bad row"):
        market.validate_csv(b"KEY,TIME_PERIOD,OBS_VALUE\nX,2024-01-25,n/a\n")


@respx.mock
def test_market_refetches_open_year_but_not_closed_years(client, tmp_path):
    s = market.Series("t", "YC", "K", 2020)
    route = respx.get(market.API_URL.format(flow="YC", key="K")).mock(return_value=httpx.Response(200, text=CSV_OK))
    zone = LandingZone(tmp_path)
    today = date(2026, 3, 1)

    market.ingest_market(client, zone, [2025, 2026], today=today, series=[s])
    assert route.call_count == 2

    rerun = market.ingest_market(client, zone, [2025, 2026], today=today, series=[s])
    assert rerun.skipped == ["t/2025"]
    assert rerun.fetched == ["t/2026"]
    assert route.call_count == 3


def test_market_ignores_years_outside_series_range(client, tmp_path):
    s = market.Series("t", "YC", "K", 2020)
    report = market.ingest_market(client, LandingZone(tmp_path), [2019, 2030], today=date(2026, 1, 1), series=[s])
    assert report.fetched == report.skipped == [] and report.failed == {}
