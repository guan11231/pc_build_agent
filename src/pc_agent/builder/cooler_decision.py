"""Cooler decision: stock_included / independent / not_required.

MVP policy:

  prefer_independent             → independent (must come from candidates).
  stock cooler shipped & ≤ 65 W  → stock_included.
  otherwise                      → independent.

`not_required` is intentionally never returned by this routine — the spec
restricts it to special situations or missing data, not standard builds.
"""

from pc_agent.models.component import Component, CoolerSpec, CpuSpec
from pc_agent.models.enums import CoolerPreference, CoolerStatus

STOCK_COOLER_TDP_LIMIT_W = 65


class CoolerDecisionError(Exception):
    """Raised when an independent cooler is required but none are available."""


def _pick_independent(
    cooler_candidates: list[Component], rank: int
) -> tuple[CoolerStatus, Component]:
    if not cooler_candidates:
        raise CoolerDecisionError(
            "Independent cooler required but no cooler candidates supplied."
        )
    if rank >= len(cooler_candidates):
        raise CoolerDecisionError(
            f"Cooler candidates exhausted at rank {rank} (pool size {len(cooler_candidates)})."
        )
    pick = cooler_candidates[rank]
    assert isinstance(pick.spec, CoolerSpec), "cooler candidate must have CoolerSpec"
    return CoolerStatus.INDEPENDENT, pick


def decide_cooler(
    cpu: Component,
    cooler_preference: CoolerPreference,
    cooler_candidates: list[Component],
    *,
    rank: int = 0,
) -> tuple[CoolerStatus, Component | None]:
    """Return (status, cooler_component_or_None).

    Raises CoolerDecisionError if independent cooler is required but the
    candidate list is empty or exhausted.
    """
    assert isinstance(cpu.spec, CpuSpec)

    if cooler_preference == CoolerPreference.PREFER_INDEPENDENT:
        return _pick_independent(cooler_candidates, rank)

    stock_sufficient = (
        cpu.spec.stock_cooler_included and cpu.spec.tdp_w <= STOCK_COOLER_TDP_LIMIT_W
    )
    if stock_sufficient:
        return CoolerStatus.STOCK_INCLUDED, None

    # AUTO and PREFER_STOCK_IF_POSSIBLE both fall through here when stock is
    # not sufficient — we still need an independent cooler.
    return _pick_independent(cooler_candidates, rank)
