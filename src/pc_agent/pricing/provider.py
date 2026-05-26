"""PriceProvider interface scaffold.

Future vendor adapters (CoolPC, PChome, momo, ...) subclass `PriceProvider`.
`DummyPriceProvider` is a test double that returns canned data and never
touches the network — it exists so unit tests can exercise the provider
contract without external dependencies.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from pc_agent.models.component import Component
from pc_agent.pricing.price_record import (
    FetchedProduct,
    PriceRecord,
    make_price_record_id,
)


class PriceProviderError(Exception):
    """Raised by a PriceProvider when fetching or parsing fails recoverably
    (network errors, HTTP errors, unparseable response). Callers should
    catch this and accumulate it into a PriceUpdateReport rather than
    letting it propagate."""


class PriceProvider(ABC):
    """Abstract interface for any external price source.

    Subclasses fetch raw listings from a vendor, normalise product names,
    match listings back to canonical Components, and convert to PriceRecord
    rows that the repository can upsert.
    """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Stable identifier used as `source` in component_prices (e.g. 'coolpc')."""

    @abstractmethod
    def fetch_prices(self, query: str | Component) -> list[FetchedProduct]:
        """Return raw product listings matching `query`.

        Implementations may take a free-text search string or a Component
        to constrain the query. Concrete network calls live here.
        """

    @abstractmethod
    def normalize_product_name(self, raw_name: str) -> str:
        """Vendor-specific normalisation (lowercase, drop punctuation, ...).

        Used both internally by match_to_component and externally as a
        stable key for downstream callers.
        """

    @abstractmethod
    def match_to_component(
        self, fetched: FetchedProduct, components: list[Component]
    ) -> Component | None:
        """Try to map a fetched listing to one of the known components.

        Returns None when no confident match can be made — the caller may
        log it as an unmatched listing.
        """

    def to_price_record(
        self,
        fetched: FetchedProduct,
        component: Component,
        *,
        available_status: str = "unknown",
        fetched_at: datetime | None = None,
    ) -> PriceRecord:
        """Concrete packaging helper. Subclasses rarely need to override."""
        return PriceRecord(
            id=make_price_record_id(
                self.provider_name, component.id, fetched.raw_name
            ),
            component_id=component.id,
            source=self.provider_name,
            source_product_name=fetched.raw_name,
            price_twd=fetched.raw_price_twd,
            available_status=available_status,
            source_url=fetched.raw_url,
            fetched_at=fetched_at or datetime.now(timezone.utc),
            raw_payload_json=json.dumps(fetched.raw_payload, ensure_ascii=False)
            if fetched.raw_payload
            else None,
        )


class DummyPriceProvider(PriceProvider):
    """Offline test double — returns fixed listings, never touches the network.

    Example:
        provider = DummyPriceProvider({"Ryzen 5 7500F": 5400, "RTX 4070": 18900})
        fetched = provider.fetch_prices("7500F")
    """

    def __init__(
        self,
        fixed: dict[str, int] | None = None,
        *,
        name: str = "dummy",
    ) -> None:
        self._fixed: dict[str, int] = dict(fixed or {})
        self._name = name

    @property
    def provider_name(self) -> str:
        return self._name

    def fetch_prices(self, query: str | Component) -> list[FetchedProduct]:
        if isinstance(query, Component):
            needle = query.model
        else:
            needle = query
        needle_norm = self.normalize_product_name(needle)
        results: list[FetchedProduct] = []
        for raw_name, price in self._fixed.items():
            if needle_norm and needle_norm not in self.normalize_product_name(raw_name):
                continue
            results.append(
                FetchedProduct(
                    raw_name=raw_name,
                    raw_price_twd=price,
                    raw_url=None,
                    raw_payload={"provider": self._name},
                )
            )
        return results

    def normalize_product_name(self, raw_name: str) -> str:
        return "".join(c for c in raw_name.lower() if not c.isspace())

    def match_to_component(
        self, fetched: FetchedProduct, components: list[Component]
    ) -> Component | None:
        target = self.normalize_product_name(fetched.raw_name)
        if not target:
            return None
        for c in components:
            if self.normalize_product_name(c.model) == target:
                return c
            for alias in c.aliases:
                if self.normalize_product_name(alias) == target:
                    return c
        # Looser fallback: substring containment, only if unique.
        contains = [
            c
            for c in components
            if target in self.normalize_product_name(c.model)
            or any(target in self.normalize_product_name(a) for a in c.aliases)
        ]
        if len(contains) == 1:
            return contains[0]
        return None


__all__: list[Any] = ["PriceProvider", "PriceProviderError", "DummyPriceProvider"]
