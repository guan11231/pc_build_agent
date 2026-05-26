"""Shared usage profiles and gpu-mode derivation.

This module is intentionally outside `pc_agent.builder` so non-Builder
consumers (Researcher, Explainer, Orchestrator) can reuse the data without
importing from the Builder package. The numerical profile constants live
here as the single source of truth.
"""

from types import MappingProxyType

from pc_agent.models.enums import ComponentType, GpuMode, Usage
from pc_agent.models.requirement import UserRequirement

# ---- gaming -------------------------------------------------------------
_GAMING_RAW: dict[ComponentType, float] = {
    ComponentType.GPU: 0.35,
    ComponentType.CPU: 0.18,
    ComponentType.MB: 0.10,
    ComponentType.RAM: 0.07,
    ComponentType.SSD: 0.07,
    ComponentType.PSU: 0.08,
    ComponentType.CASE: 0.07,
    ComponentType.COOLER: 0.05,
}
GAMING_BUFFER = 0.03

# ---- office (iGPU) ------------------------------------------------------
_OFFICE_IGPU_RAW: dict[ComponentType, float] = {
    ComponentType.GPU: 0.00,
    ComponentType.CPU: 0.30,
    ComponentType.MB: 0.15,
    ComponentType.RAM: 0.12,
    ComponentType.SSD: 0.15,
    ComponentType.PSU: 0.08,
    ComponentType.CASE: 0.10,
    ComponentType.COOLER: 0.05,
}
OFFICE_IGPU_BUFFER = 0.05

# ---- office (dGPU) ------------------------------------------------------
_OFFICE_DGPU_RAW: dict[ComponentType, float] = {
    ComponentType.GPU: 0.15,
    ComponentType.CPU: 0.25,
    ComponentType.MB: 0.13,
    ComponentType.RAM: 0.12,
    ComponentType.SSD: 0.12,
    ComponentType.PSU: 0.08,
    ComponentType.CASE: 0.08,
    ComponentType.COOLER: 0.04,
}
OFFICE_DGPU_BUFFER = 0.03

GAMING_PROFILE = MappingProxyType(_GAMING_RAW)
OFFICE_IGPU_PROFILE = MappingProxyType(_OFFICE_IGPU_RAW)
OFFICE_DGPU_PROFILE = MappingProxyType(_OFFICE_DGPU_RAW)


def determine_gpu_mode(requirement: UserRequirement) -> GpuMode:
    """Gaming → discrete. Office + discrete need → discrete. Otherwise → integrated."""
    if requirement.usage == Usage.GAMING:
        return GpuMode.DISCRETE
    if requirement.discrete_gpu_needs:
        return GpuMode.DISCRETE
    return GpuMode.INTEGRATED


def get_budget_profile(
    usage: Usage, gpu_mode: GpuMode
) -> MappingProxyType[ComponentType, float]:
    if usage == Usage.GAMING:
        return GAMING_PROFILE
    if gpu_mode == GpuMode.DISCRETE:
        return OFFICE_DGPU_PROFILE
    return OFFICE_IGPU_PROFILE


def category_target_twd(
    budget_twd: int,
    profile: MappingProxyType[ComponentType, float],
    ctype: ComponentType,
) -> int:
    return int(budget_twd * profile.get(ctype, 0.0))


__all__ = [
    "GAMING_BUFFER",
    "GAMING_PROFILE",
    "OFFICE_DGPU_BUFFER",
    "OFFICE_DGPU_PROFILE",
    "OFFICE_IGPU_BUFFER",
    "OFFICE_IGPU_PROFILE",
    "category_target_twd",
    "determine_gpu_mode",
    "get_budget_profile",
]
