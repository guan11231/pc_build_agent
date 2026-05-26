"""Pricing data models.

  PriceRecord     — one observed price for a (component, source, product).
  FetchedProduct  — raw payload a PriceProvider returns before it has been
                    matched to a Component. Lives here so providers and the
                    repository share a single canonical shape.
  EffectivePrice  — what the repository returns as "the price to use right
                    now" after applying staleness and fallback rules.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PriceRecord(BaseModel):
    """A row in component_prices.

    Invariants enforced here so the DB layer never has to defensively re-check:
    * `source_product_name` is always a string (defaults to ""). NULL cannot
      sneak into the UNIQUE (component_id, source, source_product_name) key.
    * `raw_payload_json`, if present, must be valid JSON. HTML or other raw
      snippets must be wrapped, e.g. `{"html_snippet": "...", ...}`.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    component_id: str
    source: str
    source_product_name: str = ""
    price_twd: int | None = Field(default=None, ge=0)
    available_status: str = "unknown"
    source_url: str | None = None
    fetched_at: datetime
    raw_payload_json: str | None = None

    @field_validator("raw_payload_json")
    @classmethod
    def _validate_raw_payload_is_json(cls, v: str | None) -> str | None:
        if v is None:
            return v
        try:
            json.loads(v)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(
                "raw_payload_json must be a valid JSON string; wrap raw HTML/text "
                "in an object like {\"html_snippet\": \"...\"}"
            ) from exc
        return v


class FetchedProduct(BaseModel):
    """Raw product listing as a PriceProvider sees it before matching."""

    model_config = ConfigDict(extra="forbid")

    raw_name: str
    raw_price_twd: int | None = Field(default=None, ge=0)
    raw_url: str | None = None
    raw_payload: dict | None = None


class EffectivePrice(BaseModel):
    """Result of get_effective_price_for_component."""

    model_config = ConfigDict(extra="forbid")

    component_id: str
    price_twd: int
    source: str          # observed source or "seed_fallback"
    fetched_at: datetime | None  # None when source == "seed_fallback"
    is_fresh: bool       # True iff sourced from a non-stale price record


def make_price_record_id(source: str, component_id: str, source_product_name: str) -> str:
    """Deterministic id derived from the natural key, so upserts match the
    UNIQUE (component_id, source, source_product_name) constraint."""
    raw = f"{source}|{component_id}|{source_product_name or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
