"""Crawler primitives shared across forum sources.

`BaseCrawler` only handles rate-limiting and fetcher injection. Concrete
crawlers subclass it to implement source-specific URL conventions and HTML
parsing. Tests inject a `fetcher` callable returning canned HTML — no real
network requests in unit tests.
"""

from __future__ import annotations

import time
from typing import Callable


class CrawlerError(Exception):
    """Raised by a crawler when fetching or parsing fails recoverably
    (network errors, HTTP errors, malformed HTML). Tests should be able to
    assert on this without catching `Exception`.
    """


Fetcher = Callable[[str], str]


class BaseCrawler:
    def __init__(
        self,
        *,
        rate_limit_seconds: float = 1.0,
        fetcher: Fetcher | None = None,
    ) -> None:
        if rate_limit_seconds < 0:
            raise ValueError("rate_limit_seconds must be non-negative")
        self.rate_limit_seconds = rate_limit_seconds
        self._fetcher: Fetcher = fetcher if fetcher is not None else self._default_fetcher
        self._last_fetch_at: float | None = None

    def _default_fetcher(self, url: str) -> str:
        """Concrete crawlers must override or override the constructor's
        `fetcher` argument."""
        raise NotImplementedError(
            "Concrete crawler must implement _default_fetcher or be constructed "
            "with a `fetcher=` callable."
        )

    def _wait_for_rate_limit(self) -> None:
        if self._last_fetch_at is None or self.rate_limit_seconds == 0:
            return
        elapsed = time.monotonic() - self._last_fetch_at
        if elapsed < self.rate_limit_seconds:
            time.sleep(self.rate_limit_seconds - elapsed)

    def fetch(self, url: str) -> str:
        self._wait_for_rate_limit()
        try:
            return self._fetcher(url)
        finally:
            self._last_fetch_at = time.monotonic()
