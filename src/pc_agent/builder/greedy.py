"""Main greedy build algorithm.

Pipeline per attempt:

  1. Determine gpu_mode and selection order.
  2. Sort each candidate pool by total_score (desc), then by price (asc) for
     stable tie-breaking and to leave budget headroom.
  3. For each category in order, pick the rank-`offset` candidate among those
     still feasible against the partial selection so far.
  4. Decide cooler (stock / independent) based on the chosen CPU and pref.
  5. Compute total price.
       over budget   → downgrade most expensive bumpable category, retry.
  6. Run the compatibility engine on the assembled Build.
       critical fail → bump rank of latest implicated category, retry.
  7. Mark LOW_UTILIZATION (gaming or office) when total < budget × 0.85.

Retries are bounded (MAX_ATTEMPTS = 5). On exhaustion or unrecoverable state
a BuilderError is raised with a precise message — never a silent crash.
"""

from pc_agent.builder.budget_check import (
    budget_warning_for,
    is_low_utilization,
    is_over_budget,
)
from pc_agent.builder.cooler_decision import CoolerDecisionError, decide_cooler
from pc_agent.builder.order import selection_order
from pc_agent.builder.psu_calc import effective_gpu_tdp, required_psu_wattage
from pc_agent.builder.upgrade import try_upgrade_pass
from pc_agent.compatibility import check_build
from pc_agent.profiles import determine_gpu_mode, get_budget_profile
from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityReport
from pc_agent.models.component import (
    CaseSpec,
    Component,
    CpuSpec,
    GpuSpec,
    MbSpec,
    PsuSpec,
    RamSpec,
)
from pc_agent.models.enums import (
    BudgetWarning,
    ComponentType,
    CoolerStatus,
    GpuMode,
    RuleSeverity,
    RuleStatus,
    Usage,
)
from pc_agent.models.requirement import UserRequirement
from pc_agent.models.scoring import ScoredComponent

MAX_ATTEMPTS = 5


class BuilderError(Exception):
    """Raised when the greedy builder cannot produce a valid build."""


class _CategoryInfeasible(BuilderError):
    """Internal: a category had no feasible candidate at its current rank."""

    def __init__(self, ct: ComponentType, reason: str):
        self.ct = ct
        super().__init__(f"{ct.value}: {reason}")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def build(
    requirement: UserRequirement,
    candidate_pool: dict[ComponentType, list[ScoredComponent]],
) -> tuple[Build, CompatibilityReport]:
    gpu_mode = determine_gpu_mode(requirement)
    profile = get_budget_profile(requirement.usage, gpu_mode)  # noqa: F841 (kept for later)
    order = selection_order(requirement.usage, gpu_mode)

    pools: dict[ComponentType, list[ScoredComponent]] = {
        ct: _sort_pool(candidate_pool.get(ct, [])) for ct in (*order, ComponentType.COOLER)
    }
    rank_offsets: dict[ComponentType, int] = {ct: 0 for ct in pools}

    last_error: str | None = None

    for _attempt in range(MAX_ATTEMPTS):
        try:
            selected = _attempt_select(pools, order, gpu_mode, rank_offsets)
        except _CategoryInfeasible as exc:
            last_error = str(exc)
            if not _bump_predecessor(order, exc.ct, pools, rank_offsets):
                raise BuilderError(
                    f"No feasible selection: {exc}. "
                    f"All earlier categories exhausted while searching."
                ) from exc
            continue

        # Cooler decision (may need to bump CPU rank if pool empty)
        cpu = selected[ComponentType.CPU]
        cooler_components = [sc.component for sc in pools.get(ComponentType.COOLER, [])]
        try:
            cooler_status, cooler_comp = decide_cooler(
                cpu,
                requirement.cooler_preference,
                cooler_components,
                rank=rank_offsets[ComponentType.COOLER],
            )
        except CoolerDecisionError as exc:
            last_error = f"cooler: {exc}"
            # Try a different CPU (one that maybe has a stock cooler).
            if not _bump_with_reset(ComponentType.CPU, order, pools, rank_offsets):
                raise BuilderError(
                    f"Cannot satisfy cooler requirement: {exc}. "
                    f"No alternative CPU candidates."
                ) from exc
            continue

        # Assemble items dict — explicit GPU=None / COOLER=None where applicable.
        items = _assemble_items(selected, cooler_comp, gpu_mode)
        total = sum((c.seed_price_twd or 0) for c in items.values() if c is not None)

        # Over budget → try to downgrade the most expensive bumpable category.
        if is_over_budget(total, requirement.budget_twd):
            target = _pick_downgrade(items, order, pools, rank_offsets)
            if target is None:
                raise BuilderError(
                    f"Build total {total} TWD exceeds budget {requirement.budget_twd} TWD; "
                    f"no downgrade options left."
                )
            rank_offsets[target] += 1
            last_error = f"over budget by {total - requirement.budget_twd} TWD"
            continue

        # Construct Build (utilisation is guaranteed ≤ 1 here).
        utilization = total / requirement.budget_twd if requirement.budget_twd > 0 else 0.0
        warning = budget_warning_for(total, requirement.budget_twd, requirement.usage)
        build_obj = Build(
            items=items,
            gpu_mode=gpu_mode,
            cooler_status=cooler_status,
            total_price_twd=total,
            budget_utilization=min(1.0, max(0.0, utilization)),
            budget_warning=warning,
        )

        report = check_build(build_obj)
        if report.has_critical_error:
            offender = _find_critical_offender(report, items, order, pools, rank_offsets)
            if offender is None:
                msg = "; ".join(
                    f"{c.rule_id} {c.message}"
                    for c in report.checks
                    if c.severity == RuleSeverity.CRITICAL and c.status == RuleStatus.FAIL
                )
                raise BuilderError(
                    f"Critical compatibility errors persist after backtracking: {msg}"
                )
            rank_offsets[offender] += 1
            last_error = f"critical compat error; bumping {offender.value}"
            continue

        # Gaming low-utilisation builds get an additional upgrade pass that
        # tries to spend remaining headroom on GPU → CPU → RAM → SSD. Office
        # builds and already-near-budget gaming builds are returned as-is
        # (the upgrade module handles eligibility checks internally).
        _ = is_low_utilization  # referenced via warning above
        build_obj, report, upgrade_notes = try_upgrade_pass(
            build=build_obj,
            compat_report=report,
            requirement=requirement,
            candidate_pool=pools,
        )
        if upgrade_notes:
            build_obj = build_obj.model_copy(update={"upgrade_notes": upgrade_notes})
        return build_obj, report

    raise BuilderError(
        f"Failed to produce a valid build in {MAX_ATTEMPTS} attempts. Last issue: {last_error}"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sort_pool(pool: list[ScoredComponent]) -> list[ScoredComponent]:
    """Sort by total_score desc; tie-break by price asc (None → +inf)."""

    def key(sc: ScoredComponent) -> tuple[float, float]:
        price = sc.component.seed_price_twd
        return (-sc.total_score, float("inf") if price is None else float(price))

    return sorted(pool, key=key)


def _attempt_select(
    pools: dict[ComponentType, list[ScoredComponent]],
    order: list[ComponentType],
    gpu_mode: GpuMode,
    rank_offsets: dict[ComponentType, int],
) -> dict[ComponentType, Component]:
    selected: dict[ComponentType, Component] = {}
    for ct in order:
        if ct == ComponentType.COOLER:
            continue  # cooler is handled outside of greedy selection
        pool = pools.get(ct, [])
        if not pool:
            raise _CategoryInfeasible(ct, "candidate pool is empty")
        feasible = [sc for sc in pool if _is_feasible(sc.component, ct, selected, gpu_mode)]
        if not feasible:
            raise _CategoryInfeasible(
                ct, "no candidate satisfies hard constraints from prior selection"
            )
        rank = rank_offsets[ct]
        if rank >= len(feasible):
            raise _CategoryInfeasible(
                ct, f"feasible candidates exhausted at rank {rank} (size {len(feasible)})"
            )
        selected[ct] = feasible[rank].component
    return selected


def _is_feasible(
    component: Component,
    ctype: ComponentType,
    selected: dict[ComponentType, Component],
    gpu_mode: GpuMode,
) -> bool:
    """Hard-constraint filter. Returns True iff `component` is consistent with
    the already-selected pieces (whatever happens to be in `selected`)."""

    cpu = selected.get(ComponentType.CPU)
    mb = selected.get(ComponentType.MB)
    gpu = selected.get(ComponentType.GPU)
    psu = selected.get(ComponentType.PSU)

    if ctype == ComponentType.CPU:
        assert isinstance(component.spec, CpuSpec)
        if mb is not None:
            assert isinstance(mb.spec, MbSpec)
            if component.spec.socket != mb.spec.socket:
                return False
        # iGPU requirement only when we know we're committed to integrated mode.
        if gpu_mode == GpuMode.INTEGRATED and not component.spec.has_igpu:
            return False
        return True

    if ctype == ComponentType.MB:
        assert isinstance(component.spec, MbSpec)
        if cpu is not None:
            assert isinstance(cpu.spec, CpuSpec)
            if component.spec.socket != cpu.spec.socket:
                return False
        return True

    if ctype == ComponentType.RAM:
        assert isinstance(component.spec, RamSpec)
        if mb is not None:
            assert isinstance(mb.spec, MbSpec)
            if component.spec.gen != mb.spec.ram_gen:
                return False
            if component.spec.modules > mb.spec.ram_slots:
                return False
        return True

    if ctype == ComponentType.PSU:
        assert isinstance(component.spec, PsuSpec)
        # Only fully assessable when we know CPU. If GPU is not yet selected
        # (office dGPU mode puts GPU last) the post-build compatibility check
        # will catch any remaining shortfall and trigger backtracking.
        if cpu is not None:
            assert isinstance(cpu.spec, CpuSpec)
            gpu_tdp = effective_gpu_tdp(gpu, gpu_mode)
            required = required_psu_wattage(cpu.spec.tdp_w, gpu_tdp)
            if component.spec.wattage < required:
                return False
        return True

    if ctype == ComponentType.CASE:
        assert isinstance(component.spec, CaseSpec)
        if mb is not None:
            assert isinstance(mb.spec, MbSpec)
            if mb.spec.form_factor not in component.spec.form_factor_support:
                return False
        return True

    if ctype == ComponentType.GPU:
        assert isinstance(component.spec, GpuSpec)
        # Check against an already-selected PSU (only happens in office dGPU
        # where GPU is last). If PSU can't power this GPU, exclude it.
        if psu is not None and cpu is not None:
            assert isinstance(psu.spec, PsuSpec) and isinstance(cpu.spec, CpuSpec)
            required = required_psu_wattage(cpu.spec.tdp_w, component.spec.tdp_w)
            if psu.spec.wattage < required:
                return False
        return True

    # SSD has no hard MVP constraint.
    return True


def _assemble_items(
    selected: dict[ComponentType, Component],
    cooler_comp: Component | None,
    gpu_mode: GpuMode,
) -> dict[ComponentType, Component | None]:
    items: dict[ComponentType, Component | None] = dict(selected)
    items[ComponentType.COOLER] = cooler_comp
    # Office iGPU has no GPU in `order`; make the absence explicit.
    if gpu_mode != GpuMode.DISCRETE:
        items.setdefault(ComponentType.GPU, None)
    return items


def _bump_predecessor(
    order: list[ComponentType],
    failed_ct: ComponentType,
    pools: dict[ComponentType, list[ScoredComponent]],
    rank_offsets: dict[ComponentType, int],
) -> bool:
    """Try to bump the rank of the category just before `failed_ct`.

    Resets the failed_ct's rank (and everything after) so the new partial
    context can pick its own top feasible. Returns False if the predecessor
    is exhausted or `failed_ct` is the first in order.
    """
    idx = order.index(failed_ct)
    while idx > 0:
        prev_ct = order[idx - 1]
        if rank_offsets[prev_ct] + 1 < len(pools.get(prev_ct, [])):
            rank_offsets[prev_ct] += 1
            for later in order[idx:]:
                rank_offsets[later] = 0
            return True
        idx -= 1  # predecessor exhausted; back up further
    return False


def _bump_with_reset(
    ct: ComponentType,
    order: list[ComponentType],
    pools: dict[ComponentType, list[ScoredComponent]],
    rank_offsets: dict[ComponentType, int],
) -> bool:
    """Bump rank of `ct` and reset every category that comes after it."""
    if ct not in order:
        return False
    if rank_offsets[ct] + 1 >= len(pools.get(ct, [])):
        return False
    rank_offsets[ct] += 1
    idx = order.index(ct)
    for later in order[idx + 1 :]:
        rank_offsets[later] = 0
    return True


def _pick_downgrade(
    items: dict[ComponentType, Component | None],
    order: list[ComponentType],
    pools: dict[ComponentType, list[ScoredComponent]],
    rank_offsets: dict[ComponentType, int],
) -> ComponentType | None:
    """Choose the most expensive selected category that still has more
    candidates available. COOLER is excluded — it is decided procedurally,
    not by ranking among scored candidates of equivalent role.
    """
    candidates: list[tuple[int, str, ComponentType]] = []
    for ct, comp in items.items():
        if comp is None or ct == ComponentType.COOLER:
            continue
        if rank_offsets.get(ct, 0) + 1 >= len(pools.get(ct, [])):
            continue
        price = comp.seed_price_twd or 0
        candidates.append((price, ct.value, ct))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][2]


def _find_critical_offender(
    report: CompatibilityReport,
    items: dict[ComponentType, Component | None],
    order: list[ComponentType],
    pools: dict[ComponentType, list[ScoredComponent]],
    rank_offsets: dict[ComponentType, int],
) -> ComponentType | None:
    """Among components implicated by any FAIL critical check, return the one
    latest in selection order that still has more candidates."""
    id_to_type: dict[str, ComponentType] = {}
    for ct, comp in items.items():
        if comp is not None:
            id_to_type[comp.id] = ct

    order_index = {ct: i for i, ct in enumerate(order)}

    best: tuple[int, ComponentType] | None = None
    for check in report.checks:
        if check.severity != RuleSeverity.CRITICAL or check.status != RuleStatus.FAIL:
            continue
        for cid in check.related_components:
            ct = id_to_type.get(cid)
            if ct is None:
                continue
            if rank_offsets.get(ct, 0) + 1 >= len(pools.get(ct, [])):
                continue  # no more candidates for this type
            idx = order_index.get(ct, -1)
            if best is None or idx > best[0]:
                best = (idx, ct)
    return None if best is None else best[1]
