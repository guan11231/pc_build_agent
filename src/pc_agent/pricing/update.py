"""Price update pipeline.

Walks the components table, asks a `PriceProvider` for matching listings,
and upserts a `PriceRecord` for the first confident match. Returns a
`PriceUpdateReport` summarising counts and any per-component errors.

  * Provider injection means tests don't touch the network.
  * `dry_run=True` runs the full match logic but never writes to SQLite.
  * Individual fetch / match / upsert errors accumulate in
    `report.errors`; one bad component never crashes the run.

This module deliberately does NOT touch Builder / Scoring / Compatibility —
the goal is just to populate component_prices.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.component import Component
from pc_agent.pricing.anomaly import evaluate_listing
from pc_agent.pricing.provider import PriceProvider, PriceProviderError

if TYPE_CHECKING:
    # Avoid circular import: db.repository → pricing.PriceRecord → pricing.update
    # → db.repository. `repo` is duck-typed; we only call methods on it.
    from pc_agent.db.repository import Repository


class PriceUpdateReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_name: str = ""
    fetched_listings_count: int = 0
    components_processed: int = 0
    matched_count: int = 0
    upserted_count: int = 0
    unmatched_count: int = 0
    skipped_count: int = 0          # matched but skipped by anomaly check
    warning_count: int = 0          # len(warnings); kept for quick at-a-glance
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    dry_run: bool = False


def update_component_prices(
    repo: Repository,
    provider: PriceProvider,
    *,
    component_ids: list[str] | None = None,
    dry_run: bool = False,
) -> PriceUpdateReport:
    """For each known component (or only those in `component_ids`), query
    the provider, find the first confident match, and upsert a
    PriceRecord."""
    report = PriceUpdateReport(
        provider_name=provider.provider_name,
        dry_run=dry_run,
    )

    components = _select_components(repo, component_ids, report)
    if not components:
        return report

    distinct_listings: set[str] = set()

    for component in components:
        report.components_processed += 1

        try:
            listings = provider.fetch_prices(component)
        except PriceProviderError as exc:
            report.errors.append(
                f"fetch_prices({component.id}) failed: {exc}"
            )
            continue
        except Exception as exc:  # noqa: BLE001 — defensive
            report.errors.append(
                f"fetch_prices({component.id}) raised "
                f"unexpected {type(exc).__name__}: {exc}"
            )
            continue

        for listing in listings:
            distinct_listings.add(listing.raw_name)

        matched_listing = _pick_first_confident_match(listings, component, provider)
        if matched_listing is None:
            report.unmatched_count += 1
            continue
        report.matched_count += 1

        # Anomaly sanity check — may reject the match OR attach warnings
        # to an otherwise-acceptable upsert.
        verdict = evaluate_listing(matched_listing, component)
        for w in verdict.warnings:
            report.warnings.append(w)
        if not verdict.is_valid:
            report.skipped_count += 1
            continue

        try:
            price_record = provider.to_price_record(matched_listing, component)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(
                f"to_price_record({component.id}) failed: {exc}"
            )
            continue

        if dry_run:
            report.upserted_count += 1
            continue

        try:
            repo.upsert_component_price(price_record)
            report.upserted_count += 1
        except Exception as exc:  # noqa: BLE001
            report.errors.append(
                f"upsert_component_price({component.id}) failed: {exc}"
            )

    report.fetched_listings_count = len(distinct_listings)
    report.warning_count = len(report.warnings)
    return report


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _select_components(
    repo: Repository,
    component_ids: list[str] | None,
    report: PriceUpdateReport,
) -> list[Component]:
    if component_ids is None:
        return repo.list_components()
    selected: list[Component] = []
    for cid in component_ids:
        comp = repo.get_component_by_id(cid)
        if comp is None:
            report.errors.append(f"unknown component_id: {cid}")
            continue
        selected.append(comp)
    return selected


def _pick_first_confident_match(
    listings,
    component: Component,
    provider: PriceProvider,
):
    """Iterate listings and return the first whose `match_to_component`
    independently maps back to `component`. The double check guards
    against a provider's fetch-side filter being too loose."""
    for listing in listings:
        if listing.raw_price_twd is None:
            continue
        matched = provider.match_to_component(listing, [component])
        if matched is not None and matched.id == component.id:
            return listing
    return None


__all__ = ["PriceUpdateReport", "update_component_prices"]
