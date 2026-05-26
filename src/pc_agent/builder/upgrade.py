"""Gaming-only upgrade pass.

When a gaming build leaves significant headroom (<85% of budget), this
module tries to spend more of it on the components that move the needle:
GPU first, then CPU, then RAM/SSD. Each iteration is bounded by:

  * the new component must cost more than what it replaces,
  * its final_score must not regress more than 0.10,
  * the total must stay within budget,
  * the compatibility engine must still pass.

PSU is only touched as a *supporting* upgrade when a GPU/CPU swap pushes
power needs past the existing PSU's wattage. Case and cooler are never
upgraded by this pass — they're only touched if the compatibility engine
forces it (out of MVP scope, no current rule does).

Office builds are explicitly *not* upgraded; they receive a note explaining
why (so the CLI output makes the intent visible).
"""

from __future__ import annotations

from typing import Iterable

from pc_agent.builder.psu_calc import effective_gpu_tdp, required_psu_wattage
from pc_agent.compatibility import check_build
from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityReport
from pc_agent.models.component import (
    Component,
    CpuSpec,
    GpuSpec,
    PsuSpec,
    RamSpec,
    SsdSpec,
)
from pc_agent.models.enums import (
    BudgetWarning,
    ComponentType,
    GpuMode,
    GpuTier,
    Usage,
)
from pc_agent.models.requirement import UserRequirement
from pc_agent.models.scoring import ScoredComponent

# Public knobs (also imported by tests).
LOW_UTILIZATION_FLOOR: float = 0.85
SCORE_TOLERANCE: float = 0.10
DEFAULT_MAX_ITERATIONS: int = 5

# Non-regression tuning. These tolerances are intentionally tight — the
# goal is to catch "more expensive but objectively weaker" swaps, not to
# block legitimate niche choices (e.g. fewer-core CPU with much higher
# IPC, which the MVP doesn't model anyway).
_CPU_PERF_FLOOR_RATIO: float = 0.9  # new (cores×threads) ≥ 0.9 × old
_CAPACITY_BOOST_FOR_SPEED_REGRESSION: float = 1.5  # RAM/SSD: 50% bigger to forgive a slower spec

_GPU_TIER_RANK: dict[GpuTier, int] = {
    GpuTier.ENTRY: 1,
    GpuTier.MID: 2,
    GpuTier.HIGH: 3,
    GpuTier.FLAGSHIP: 4,
}

# Order in which we attempt primary upgrades. PSU appears separately, only
# as a supporting upgrade when GPU/CPU needs it.
_UPGRADE_ORDER: tuple[ComponentType, ...] = (
    ComponentType.GPU,
    ComponentType.CPU,
    ComponentType.RAM,
    ComponentType.SSD,
)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def try_upgrade_pass(
    *,
    build: Build,
    compat_report: CompatibilityReport,
    requirement: UserRequirement,
    candidate_pool: dict[ComponentType, list[ScoredComponent]],
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
) -> tuple[Build, CompatibilityReport, list[str]]:
    """Iteratively upgrade primary components until budget headroom is gone
    or no legal upgrade remains.

    Returns the (possibly upgraded) build, latest compatibility report, and
    the list of human-readable notes describing what happened.
    """
    notes: list[str] = []

    # ---- Eligibility -------------------------------------------------
    if requirement.usage is not Usage.GAMING:
        # Surface the skip explicitly only when there's headroom; otherwise
        # silence keeps non-gaming output clean.
        if build.budget_warning is BudgetWarning.LOW_UTILIZATION:
            return build, compat_report, [
                "upgrade pass skipped: office build preserves headroom"
            ]
        return build, compat_report, []

    if compat_report.has_critical_error:
        return build, compat_report, []

    threshold = int(requirement.budget_twd * LOW_UTILIZATION_FLOOR)
    if build.total_price_twd >= threshold:
        return build, compat_report, []

    # ---- Iterative upgrade -------------------------------------------
    for iteration in range(max_iterations):
        if build.total_price_twd >= threshold:
            break

        upgrade = _next_upgrade(build, candidate_pool, requirement)
        if upgrade is None:
            notes.append("upgrade pass stopped: no legal upgrade found")
            break

        build, compat_report, note = upgrade
        notes.append(note)
    else:
        # Only runs if the loop completed without `break` — i.e. cap hit.
        notes.append(f"upgrade pass reached max iterations ({max_iterations})")

    return build, compat_report, notes


# ---------------------------------------------------------------------------
# One-iteration logic
# ---------------------------------------------------------------------------

def _next_upgrade(
    build: Build,
    candidate_pool: dict[ComponentType, list[ScoredComponent]],
    requirement: UserRequirement,
) -> tuple[Build, CompatibilityReport, str] | None:
    """Try GPU → CPU → RAM → SSD in priority order; return the first
    successful upgrade or None when nothing legal remains."""
    for ctype in _UPGRADE_ORDER:
        result = _try_upgrade_category(ctype, build, candidate_pool, requirement)
        if result is not None:
            return result
    return None


def _try_upgrade_category(
    ctype: ComponentType,
    build: Build,
    candidate_pool: dict[ComponentType, list[ScoredComponent]],
    requirement: UserRequirement,
) -> tuple[Build, CompatibilityReport, str] | None:
    """Find an upgrade for `ctype` that passes all gates. Returns the new
    (build, compat, note) tuple or None.

    Most-expensive-within-score-tolerance wins, so each iteration makes
    meaningful progress toward closing the budget gap.
    """
    current = build.items.get(ctype)
    if current is None:
        return None

    current_price = current.seed_price_twd or 0

    pool = candidate_pool.get(ctype, [])
    current_scored = _find_scored(pool, current.id)
    if current_scored is None:
        # Component not in pool (e.g. seed-injected outside Researcher) —
        # we can't reason about score tolerance, so skip safely.
        return None

    candidates: list[ScoredComponent] = []
    for sc in pool:
        if sc.component.id == current.id:
            continue
        price = sc.component.seed_price_twd or 0
        if price <= current_price:
            continue
        if sc.total_score < current_scored.total_score - SCORE_TOLERANCE:
            continue
        if not _is_non_regression(ctype, current.spec, sc.component.spec):
            # New part is more expensive but objectively weaker in the
            # category's defining axis — refuse to spend budget on it.
            continue
        candidates.append(sc)

    # Most expensive first — accelerates progress toward the threshold.
    candidates.sort(
        key=lambda sc: (-(sc.component.seed_price_twd or 0), -sc.total_score)
    )

    for candidate in candidates:
        attempt = _apply_swap(build, ctype, candidate.component, requirement)
        if attempt is None:
            continue
        new_build, new_compat = attempt

        if not new_compat.has_critical_error:
            note = _format_upgrade_note(ctype, current, candidate.component)
            return new_build, new_compat, note

        # The swap broke compatibility. The only failure mode we know how to
        # rescue is PSU wattage — try a supporting PSU upgrade. (Other
        # failures, e.g. socket mismatch from a CPU swap, are left for the
        # next candidate.)
        if ctype in (ComponentType.GPU, ComponentType.CPU) and _is_psu_failure(new_compat):
            psu_attempt = _try_supporting_psu_upgrade(
                new_build, candidate_pool, requirement
            )
            if psu_attempt is not None:
                supported_build, supported_compat, psu_note = psu_attempt
                if not supported_compat.has_critical_error:
                    note = _format_upgrade_note(ctype, current, candidate.component)
                    return supported_build, supported_compat, f"{note}; {psu_note}"
        # else: try next candidate
    return None


# ---------------------------------------------------------------------------
# Supporting PSU upgrade (passive)
# ---------------------------------------------------------------------------

def _try_supporting_psu_upgrade(
    build: Build,
    candidate_pool: dict[ComponentType, list[ScoredComponent]],
    requirement: UserRequirement,
) -> tuple[Build, CompatibilityReport, str] | None:
    """Pick the *cheapest* PSU in the pool that meets the new required
    wattage and fits in budget. This is explicitly *not* a budget-spend
    upgrade — we want to minimise its cost so headroom remains for primary
    upgrades on later iterations."""
    current_psu = build.items.get(ComponentType.PSU)
    cpu = build.items.get(ComponentType.CPU)
    if current_psu is None or cpu is None:
        return None
    assert isinstance(cpu.spec, CpuSpec)

    gpu = build.items.get(ComponentType.GPU)
    gpu_tdp = effective_gpu_tdp(gpu, build.gpu_mode)
    required = required_psu_wattage(cpu.spec.tdp_w, gpu_tdp)

    candidates: list[ScoredComponent] = []
    for sc in candidate_pool.get(ComponentType.PSU, []):
        if sc.component.id == current_psu.id:
            continue
        assert isinstance(sc.component.spec, PsuSpec)
        if sc.component.spec.wattage >= required:
            candidates.append(sc)

    # Cheapest first — supporting upgrade should consume minimal budget.
    candidates.sort(key=lambda sc: (sc.component.seed_price_twd or 9_999_999))

    for candidate in candidates:
        attempt = _apply_swap(build, ComponentType.PSU, candidate.component, requirement)
        if attempt is None:
            continue
        new_build, new_compat = attempt
        if not new_compat.has_critical_error:
            note = (
                f"supporting PSU upgrade {current_psu.brand} {current_psu.model} "
                f"→ {candidate.component.brand} {candidate.component.model}"
            )
            return new_build, new_compat, note
    return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _apply_swap(
    build: Build,
    ctype: ComponentType,
    new_component: Component,
    requirement: UserRequirement,
) -> tuple[Build, CompatibilityReport] | None:
    """Build a hypothetical Build with the component swapped, enforce the
    budget cap, and run the compatibility engine. Returns None when the
    swap would exceed budget."""
    items = dict(build.items)
    items[ctype] = new_component
    new_total = sum((c.seed_price_twd or 0) for c in items.values() if c is not None)
    if new_total > requirement.budget_twd:
        return None
    new_build = build.model_copy(
        update={
            "items": items,
            "total_price_twd": new_total,
            "budget_utilization": min(1.0, new_total / requirement.budget_twd),
            "budget_warning": _budget_warning(new_total, requirement.budget_twd),
        }
    )
    return new_build, check_build(new_build)


def _budget_warning(total: int, budget: int) -> BudgetWarning:
    if total > budget:
        return BudgetWarning.OVER_BUDGET
    if total < budget * LOW_UTILIZATION_FLOOR:
        return BudgetWarning.LOW_UTILIZATION
    return BudgetWarning.NONE


def _find_scored(pool: Iterable[ScoredComponent], component_id: str) -> ScoredComponent | None:
    for sc in pool:
        if sc.component.id == component_id:
            return sc
    return None


def _format_upgrade_note(
    ctype: ComponentType, old: Component, new: Component
) -> str:
    return (
        f"upgraded {ctype.value} from {old.brand} {old.model} "
        f"to {new.brand} {new.model}"
    )


def _is_non_regression(ctype: ComponentType, old_spec, new_spec) -> bool:
    """Catch the 'more expensive but objectively weaker' case. Each spec
    type has a small hand-picked guard reflecting what 'a real upgrade'
    means for that category.
    """
    if ctype is ComponentType.GPU:
        assert isinstance(old_spec, GpuSpec) and isinstance(new_spec, GpuSpec)
        if _GPU_TIER_RANK[new_spec.tier] < _GPU_TIER_RANK[old_spec.tier]:
            return False
        if new_spec.vram_gb < old_spec.vram_gb:
            return False
        return True

    if ctype is ComponentType.CPU:
        assert isinstance(old_spec, CpuSpec) and isinstance(new_spec, CpuSpec)
        old_perf = old_spec.cores * old_spec.threads
        new_perf = new_spec.cores * new_spec.threads
        # `不得明顯低於` — allow up to 10% regression so a same-class chip
        # with slightly different topology isn't rejected outright.
        return new_perf >= old_perf * _CPU_PERF_FLOOR_RATIO

    if ctype is ComponentType.RAM:
        assert isinstance(old_spec, RamSpec) and isinstance(new_spec, RamSpec)
        if new_spec.capacity_gb < old_spec.capacity_gb:
            return False
        if new_spec.speed_mhz < old_spec.speed_mhz:
            # Slower RAM is OK only when the capacity boost is substantial.
            if new_spec.capacity_gb < old_spec.capacity_gb * _CAPACITY_BOOST_FOR_SPEED_REGRESSION:
                return False
        return True

    if ctype is ComponentType.SSD:
        assert isinstance(old_spec, SsdSpec) and isinstance(new_spec, SsdSpec)
        if new_spec.capacity_gb < old_spec.capacity_gb:
            return False
        if new_spec.read_mb_s < old_spec.read_mb_s:
            if new_spec.capacity_gb < old_spec.capacity_gb * _CAPACITY_BOOST_FOR_SPEED_REGRESSION:
                return False
        return True

    # Categories not covered by primary upgrades (PSU is supporting only,
    # Case / Cooler aren't upgraded by this pass) — trust the price gate.
    return True


def _is_psu_failure(report: CompatibilityReport) -> bool:
    """True iff the only critical failure is R4 (PSU wattage). When the
    failure includes anything else, supporting PSU upgrade can't help."""
    critical_failures = [
        c for c in report.checks
        if c.severity.value == "critical" and c.status.value == "fail"
    ]
    if not critical_failures:
        return False
    return all(c.rule_id == "R4" for c in critical_failures)


__all__ = [
    "DEFAULT_MAX_ITERATIONS",
    "LOW_UTILIZATION_FLOOR",
    "SCORE_TOLERANCE",
    "try_upgrade_pass",
]
