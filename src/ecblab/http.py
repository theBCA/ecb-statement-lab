"""A polite HTTP client for public sources.

Two jobs:
1. Throttle: wait at least `min_interval` seconds between requests, so we never
   hammer the ECB website.
2. Retry: transient failures (network errors, 429, 5xx) are retried with
   exponential backoff (1s, 2s, 4s, ...). Permanent failures (404, 403) are not
   retried: asking again will not change the answer.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable

import httpx

log = logging.getLogger(__name__)

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
USER_AGENT = "ecb-statement-lab/0.1 (research project)"


class PoliteClient:
    def __init__(
        self,
        base_url: str = "",
        *,
        min_interval: float = 1.0,
        max_retries: int = 4,
        backoff: float = 1.0,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client or httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff = backoff
        # Injected so tests can run instantly and assert on the waits.
        self._sleep = sleep
        self._last_request = float("-inf")

    def get(self, url: str, **kwargs) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                response = self._client.get(url, **kwargs)
            except httpx.TransportError as exc:  # DNS, connection reset, timeout
                error: Exception = exc
                retry_after = None
            else:
                if response.status_code not in RETRY_STATUS:
                    response.raise_for_status()  # 404 etc. -> raise, no retry
                    return response
                error = httpx.HTTPStatusError(
                    f"HTTP {response.status_code} for {url}",
                    request=response.request,
                    response=response,
                )
                retry_after = _parse_retry_after(response)

            if attempt == self.max_retries:
                raise error
            wait = retry_after if retry_after is not None else self.backoff * 2**attempt
            log.warning("attempt %d for %s failed (%s); retrying in %.1fs", attempt + 1, url, error, wait)
            self._sleep(wait)
        raise AssertionError("unreachable")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _throttle(self) -> None:
        gap = self.min_interval - (time.monotonic() - self._last_request)
        if gap > 0:
            self._sleep(gap)
        self._last_request = time.monotonic()


def _parse_retry_after(response: httpx.Response) -> float | None:
    """A server that says 'Retry-After: 10' knows better than our backoff."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date form; fall back to our own backoff
