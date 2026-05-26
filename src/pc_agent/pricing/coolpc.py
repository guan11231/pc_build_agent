"""CoolPC (原價屋) price provider.

Designed to fetch component prices from a CoolPC-style listing page while
satisfying the project's safety constraints:

  * fetcher is injectable so tests never touch the network,
  * rate-limited (default 2.0 s between requests),
  * stdlib-only HTTP (no `requests` / `httpx` dependency),
  * never bypasses login, CAPTCHA, or robots — the production fetcher
    just calls a public listing URL with a custom User-Agent and a
    timeout,
  * all failures become `PriceProviderError`; the pipeline catches them
    and continues.

CoolPC ships its product list as one big HTML page rather than a
per-product API. To avoid re-hitting the site for every Component, the
provider fetches the listing once and caches the parsed results
in-memory; `fetch_prices(query)` filters the cache.
"""

from __future__ import annotations

import re
import time
from typing import Callable

from bs4 import BeautifulSoup

from pc_agent.models.component import Component
from pc_agent.pricing.price_record import FetchedProduct, PriceRecord, make_price_record_id
from pc_agent.pricing.provider import PriceProvider, PriceProviderError

# Production endpoint. The fetcher always receives this exact URL — no
# query parameters, no auth, no cookie tricks.
COOLPC_LISTING_URL = "https://www.coolpc.com.tw/evaluate.php"

_PRICE_MIN = 100
_PRICE_MAX = 200_000

# Matches a single "Name, [currency]Price" entry. Anchored end-of-string
# so we don't capture trailing junk.
_LINE_RE = re.compile(
    r"""
    ^\s*
    (?P<name>.+?)
    \s*[,，]\s*
    (?:NT\$|NT|\$|TWD\s*)?
    \s*
    (?P<price>\d{1,3}(?:,\d{3})+|\d{3,7})
    \s*(?:元|TWD)?
    \s*$
    """,
    re.VERBOSE,
)


class CoolPCPriceProvider(PriceProvider):
    def __init__(
        self,
        *,
        listing_url: str = COOLPC_LISTING_URL,
        rate_limit_seconds: float = 2.0,
        timeout_seconds: float = 10.0,
        fetcher: Callable[[str], str] | None = None,
        user_agent: str = "pc-agent-mvp/0.1 (educational; not for commercial use)",
    ) -> None:
        if rate_limit_seconds < 0:
            raise ValueError("rate_limit_seconds must be non-negative")
        self._listing_url = listing_url
        self._rate_limit_seconds = rate_limit_seconds
        self._timeout_seconds = timeout_seconds
        self._fetcher: Callable[[str], str] = (
            fetcher if fetcher is not None else self._default_fetcher
        )
        self._user_agent = user_agent
        self._last_fetch_at: float | None = None
        self._cached_listing: list[FetchedProduct] | None = None

    # -- provider interface ---------------------------------------------

    @property
    def provider_name(self) -> str:
        return "coolpc"

    def fetch_prices(self, query: str | Component) -> list[FetchedProduct]:
        """Return all CoolPC listings whose normalised name contains the
        query (or every listing if the query is empty). The listing is
        fetched at most once per provider instance — `fetch_prices` is
        safe to call many times."""
        all_listings = self.fetch_listing()
        if isinstance(query, Component):
            needle = self.normalize_product_name(query.model)
        else:
            needle = self.normalize_product_name(str(query or ""))
        if not needle:
            return list(all_listings)
        return [
            p for p in all_listings
            if needle in self.normalize_product_name(p.raw_name)
        ]

    def normalize_product_name(self, raw_name: str) -> str:
        s = (raw_name or "").lower()
        # Strip parenthetical content + common punctuation so 'B650 Tomahawk WiFi'
        # matches 'B650 Tomahawk (WiFi)'.
        s = re.sub(r"\([^)]*\)|（[^）]*）", " ", s)
        s = re.sub(r"[,，.,。/\\\-_]+", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def match_to_component(
        self, fetched: FetchedProduct, components: list[Component]
    ) -> Component | None:
        target = self.normalize_product_name(fetched.raw_name)
        if not target:
            return None

        # 1. Exact match on canonical model.
        for c in components:
            if self.normalize_product_name(c.model) == target:
                return c
        # 2. Exact match on any alias.
        for c in components:
            for alias in c.aliases:
                if self.normalize_product_name(alias) == target:
                    return c
        # 3. Longest substring match — alias must be inside the listing name.
        contains: list[tuple[int, Component]] = []
        for c in components:
            for needle in [c.model, *c.aliases]:
                norm = self.normalize_product_name(needle)
                if norm and len(norm) >= 3 and norm in target:
                    contains.append((len(norm), c))
                    break
        if contains:
            contains.sort(reverse=True, key=lambda x: x[0])
            return contains[0][1]
        return None

    # -- listing fetch / parse ------------------------------------------

    def fetch_listing(self) -> list[FetchedProduct]:
        """Fetch the full CoolPC product listing (cached after first call)."""
        if self._cached_listing is not None:
            return self._cached_listing

        self._wait_rate_limit()
        try:
            body = self._fetcher(self._listing_url)
        except PriceProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PriceProviderError(
                f"failed to fetch CoolPC listing from {self._listing_url}: {exc}"
            ) from None
        finally:
            self._last_fetch_at = time.monotonic()

        self._cached_listing = self.parse_listing(body)
        return self._cached_listing

    @staticmethod
    def parse_listing(body: str) -> list[FetchedProduct]:
        """Parse a CoolPC listing from HTML or plain text. Tries each line
        against `_LINE_RE`; skips lines that don't match. Lines whose
        captured price falls outside [{_PRICE_MIN}, {_PRICE_MAX}] are
        ignored as noise."""
        text = _strip_html(body) if "<" in body and ">" in body else body
        results: list[FetchedProduct] = []
        seen: set[str] = set()
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            m = _LINE_RE.match(line)
            if m is None:
                continue
            try:
                price = int(m.group("price").replace(",", ""))
            except ValueError:
                continue
            if not (_PRICE_MIN <= price <= _PRICE_MAX):
                continue
            name = m.group("name").strip()
            # Dedupe identical entries.
            key = f"{name}|{price}"
            if key in seen:
                continue
            seen.add(key)
            results.append(
                FetchedProduct(
                    raw_name=name,
                    raw_price_twd=price,
                    raw_url=None,
                    raw_payload={"line": line},
                )
            )
        return results

    # -- HTTP --

    def _wait_rate_limit(self) -> None:
        if self._last_fetch_at is None or self._rate_limit_seconds == 0:
            return
        elapsed = time.monotonic() - self._last_fetch_at
        if elapsed < self._rate_limit_seconds:
            time.sleep(self._rate_limit_seconds - elapsed)

    def _default_fetcher(self, url: str) -> str:
        """Production HTTP fetch via stdlib urllib. Tests inject `fetcher=`
        so this is never reached in the unit suite."""
        import urllib.error
        import urllib.request

        req = urllib.request.Request(url, headers={"User-Agent": self._user_agent})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout_seconds) as resp:  # noqa: S310
                charset = resp.headers.get_content_charset() or "utf-8"
                return resp.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as exc:
            raise PriceProviderError(
                f"HTTP {exc.code} for {url}: {exc.reason}"
            ) from exc
        except urllib.error.URLError as exc:
            raise PriceProviderError(f"network error for {url}: {exc}") from exc
        except TimeoutError as exc:
            raise PriceProviderError(f"timeout fetching {url}") from exc


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _strip_html(html: str) -> str:
    """Use BeautifulSoup to extract text from HTML so line-based parsers
    can run on either flavour of input."""
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text("\n")


def coolpc_price_record(
    fetched: FetchedProduct,
    component: Component,
    *,
    fetched_at,
    available_status: str = "available",
    source_url: str | None = COOLPC_LISTING_URL,
) -> PriceRecord:
    """Convenience builder so callers can produce a CoolPC PriceRecord
    without instantiating a provider."""
    import json
    payload = json.dumps({"line": fetched.raw_name}, ensure_ascii=False)
    return PriceRecord(
        id=make_price_record_id("coolpc", component.id, fetched.raw_name),
        component_id=component.id,
        source="coolpc",
        source_product_name=fetched.raw_name,
        price_twd=fetched.raw_price_twd,
        available_status=available_status,
        source_url=source_url,
        fetched_at=fetched_at,
        raw_payload_json=payload,
    )


__all__ = [
    "COOLPC_LISTING_URL",
    "CoolPCPriceProvider",
    "coolpc_price_record",
]
