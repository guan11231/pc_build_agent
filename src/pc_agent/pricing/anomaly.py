"""Price anomaly / sanity-check rules.

Sits between the matcher and the SQLite upsert. Every match goes through
`evaluate_listing` which returns:

  * `is_valid=False, warnings=[...]` — the listing must be SKIPPED (out
    of plausible range, name-similarity too weak, malformed price).
  * `is_valid=True, warnings=[...]` — non-fatal observations (big diff
    from seed price, suspicious downward jump). Still upserted; the
    warning is bubbled up into `PriceUpdateReport.warnings` so
    operators / Hermes can act on it.

Pure functions only. No DB, no LLM, no network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pc_agent.models.component import Component
from pc_agent.pricing.price_record import FetchedProduct

# Tunable thresholds.
PRICE_FLOOR_TWD: int = 100
PRICE_CEILING_TWD: int = 200_000
SEED_DIVERGENCE_THRESHOLD: float = 0.40   # |delta| / seed > 40% → warning
MIN_TOKEN_LEN_FOR_OVERLAP: int = 3        # ignore one/two-letter junk tokens

# Hyphen kept so "i5-14400F" survives as a single token; useful for product codes.
_TOKEN_RE = re.compile(r"[A-Za-z0-9\-]+")


@dataclass
class PriceAnomalyVerdict:
    """Outcome of a single anomaly evaluation.

    `is_valid=False` ⇒ skip this listing (don't upsert). The warnings list
    is *always* surfaced regardless of validity so operators see why we
    refused to write OR what's suspicious about a write we did make.
    """

    is_valid: bool
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Individual checks (each returns warning text or None)
# ---------------------------------------------------------------------------

def implausible_price_warning(
    price: int | None, component_id: str
) -> str | None:
    """Skip-worthy if the price is missing, non-positive, or outside the
    sane TWD band. The parser already filters most of these — this is
    defence-in-depth for any provider that doesn't."""
    if price is None or price <= 0:
        return (
            f"{component_id}: implausible price {price!r}; skipped"
        )
    if price < PRICE_FLOOR_TWD or price > PRICE_CEILING_TWD:
        return (
            f"{component_id}: out-of-range price {price} "
            f"(allowed {PRICE_FLOOR_TWD}–{PRICE_CEILING_TWD}); skipped"
        )
    return None


def seed_divergence_warning(
    price: int, seed_price: int | None, component_id: str,
    *, threshold: float = SEED_DIVERGENCE_THRESHOLD,
) -> str | None:
    """Non-fatal: flag prices that differ >threshold% from the seed.
    Could be a promotion, a market shift, or a misread — operators decide."""
    if not seed_price or seed_price <= 0:
        return None
    ratio = abs(price - seed_price) / seed_price
    if ratio <= threshold:
        return None
    direction = "higher" if price > seed_price else "lower"
    return (
        f"{component_id}: source price {price:,} is {ratio * 100:.0f}% "
        f"{direction} than seed price {seed_price:,}"
    )


def name_similarity_too_weak(
    source_name: str, component: Component
) -> str | None:
    """The matcher relied on substring containment, which can produce
    false positives (e.g. 'Pentium G4070' matching alias '4070'). Require
    at least one substantive token of the model / aliases to appear in
    the source name as a discrete token.
    """
    src_tokens = {t.lower() for t in _TOKEN_RE.findall(source_name or "")
                  if len(t) >= MIN_TOKEN_LEN_FOR_OVERLAP}
    if not src_tokens:
        return (
            f"{component.id}: source name {source_name!r} has no usable tokens; skipped"
        )

    canonical_tokens: set[str] = set()
    for s in (component.model, *component.aliases):
        if not s:
            continue
        canonical_tokens.update(
            t.lower() for t in _TOKEN_RE.findall(s)
            if len(t) >= MIN_TOKEN_LEN_FOR_OVERLAP
        )
    if not canonical_tokens:
        # Component has no comparable tokens — trust the matcher.
        return None

    if not (src_tokens & canonical_tokens):
        return (
            f"{component.id}: source name {source_name!r} has weak token "
            f"overlap with model {component.model!r}; skipped"
        )
    return None


# ---------------------------------------------------------------------------
# Combined evaluation
# ---------------------------------------------------------------------------

def evaluate_listing(
    listing: FetchedProduct,
    component: Component,
    *,
    seed_divergence_threshold: float = SEED_DIVERGENCE_THRESHOLD,
) -> PriceAnomalyVerdict:
    """Run every sanity check on a candidate listing. Returns a verdict
    that the pipeline uses to decide upsert / skip and how to enrich
    `PriceUpdateReport.warnings`."""
    warnings: list[str] = []

    # 1. Price must be plausible. Failure here is hard-skip.
    bad_price = implausible_price_warning(listing.raw_price_twd, component.id)
    if bad_price is not None:
        warnings.append(bad_price)
        return PriceAnomalyVerdict(is_valid=False, warnings=warnings)

    # 2. Name similarity. Failure here is hard-skip — don't trust matcher.
    weak_name = name_similarity_too_weak(listing.raw_name, component)
    if weak_name is not None:
        warnings.append(weak_name)
        return PriceAnomalyVerdict(is_valid=False, warnings=warnings)

    # 3. Seed price divergence. Soft warning, still upsert.
    div_warning = seed_divergence_warning(
        listing.raw_price_twd, component.seed_price_twd, component.id,
        threshold=seed_divergence_threshold,
    )
    if div_warning is not None:
        warnings.append(div_warning)

    return PriceAnomalyVerdict(is_valid=True, warnings=warnings)


__all__ = [
    "PRICE_CEILING_TWD",
    "PRICE_FLOOR_TWD",
    "PriceAnomalyVerdict",
    "SEED_DIVERGENCE_THRESHOLD",
    "evaluate_listing",
    "implausible_price_warning",
    "name_similarity_too_weak",
    "seed_divergence_warning",
]
