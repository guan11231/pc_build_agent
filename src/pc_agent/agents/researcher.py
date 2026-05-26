"""Researcher Agent.

Reads candidate components from the Repository and produces a scored
candidate pool. Pure read-side: no LLM, no network, no Builder decision
logic — just filtering by usage + scoring.

The Researcher must NOT import from `pc_agent.builder` (greedy decisions
live there). Shared profile data lives in `pc_agent.profiles`.
"""

from __future__ import annotations

from pc_agent.db.repository import Repository
from pc_agent.models.component import Component, CpuSpec
from pc_agent.models.enums import ComponentType, GpuMode
from pc_agent.models.requirement import UserRequirement
from pc_agent.models.scoring import ScoredComponent
from pc_agent.profiles import (
    category_target_twd,
    determine_gpu_mode,
    get_budget_profile,
)
from pc_agent.scoring import aggregate_score


def research(
    requirement: UserRequirement,
    repo: Repository,
) -> dict[ComponentType, list[ScoredComponent]]:
    """Return a candidate pool ready for Builder consumption.

    Steps:
      1. Determine gpu_mode from the requirement.
      2. Load components from the repository, filtering by usage:
           * gaming      — include discrete GPU candidates.
           * office iGPU — drop discrete GPUs; CPUs must have has_igpu=True.
           * office dGPU — include GPU only when discrete_gpu_needs is set.
      3. For each surviving component:
           * effective price ← repo.get_effective_price_for_component
           * forum score    ← repo.get_forum_score_by_component_id (may be None)
           * target budget  ← category_target_twd for this profile
           * aggregate_score combines the five sub-scores.
      4. Group results by ComponentType.
    """
    gpu_mode = determine_gpu_mode(requirement)
    profile = get_budget_profile(requirement.usage, gpu_mode)

    pool: dict[ComponentType, list[ScoredComponent]] = {}

    for comp in repo.list_components():
        if not _passes_usage_filter(comp, gpu_mode):
            continue

        eff_price = repo.get_effective_price_for_component(comp.id)
        price_override = eff_price.price_twd if eff_price else comp.seed_price_twd

        fs = repo.get_forum_score_by_component_id(comp.id)

        target = category_target_twd(requirement.budget_twd, profile, comp.type)
        target_arg = target if target > 0 else None  # 0% allocation → neutral budget_fit

        scored = aggregate_score(
            component=comp,
            requirement=requirement,
            forum_score_obj=fs,
            target_budget_twd=target_arg,
            price_override_twd=price_override,
        )
        pool.setdefault(comp.type, []).append(scored)

    return pool


def _passes_usage_filter(comp: Component, gpu_mode: GpuMode) -> bool:
    """Hard inclusion/exclusion based on (component type, gpu_mode)."""
    if comp.type == ComponentType.GPU:
        # Discrete GPUs only when we're committed to discrete mode.
        return gpu_mode == GpuMode.DISCRETE
    if comp.type == ComponentType.CPU:
        # iGPU mode requires CPUs that have integrated graphics.
        assert isinstance(comp.spec, CpuSpec)
        if gpu_mode == GpuMode.INTEGRATED and not comp.spec.has_igpu:
            return False
    return True
