"""Usage-match score: how well does this component suit the user's stated usage?

For gaming we reward strong GPU tier, high-core CPUs, and ≥16 GB RAM.
For office (the default, no discrete-GPU need) we reward CPU with iGPU,
NVMe SSDs, and penalise discrete GPUs. If the user explicitly states
discrete_gpu_needs, a discrete GPU becomes acceptable again.
"""

from pc_agent.models.component import (
    Component,
    CpuSpec,
    GpuSpec,
    RamSpec,
    SsdSpec,
)
from pc_agent.models.enums import ComponentType, GpuTier, Interface, Usage
from pc_agent.models.requirement import UserRequirement

_NEUTRAL = 0.7  # peripheral components default

_GAMING_GPU_TIER = {
    GpuTier.ENTRY: 0.40,
    GpuTier.MID: 0.70,
    GpuTier.HIGH: 0.90,
    GpuTier.FLAGSHIP: 1.00,
}

_OFFICE_DGPU_NEEDED_TIER = {
    GpuTier.ENTRY: 0.65,
    GpuTier.MID: 0.85,
    GpuTier.HIGH: 0.90,
    GpuTier.FLAGSHIP: 0.80,  # flagship is overkill for office workloads
}


def _gaming_match(component: Component) -> float:
    ctype = component.type
    spec = component.spec
    if ctype == ComponentType.GPU and isinstance(spec, GpuSpec):
        return _GAMING_GPU_TIER[spec.tier]
    if ctype == ComponentType.CPU and isinstance(spec, CpuSpec):
        if spec.cores >= 8:
            return 0.95
        if spec.cores >= 6:
            return 0.90
        if spec.cores >= 4:
            return 0.60
        return 0.30
    if ctype == ComponentType.RAM and isinstance(spec, RamSpec):
        if spec.capacity_gb >= 32:
            return 0.95
        if spec.capacity_gb >= 16:
            return 0.85
        if spec.capacity_gb >= 8:
            return 0.55
        return 0.30
    return _NEUTRAL


def _office_match(component: Component, has_dgpu_need: bool) -> float:
    ctype = component.type
    spec = component.spec
    if ctype == ComponentType.GPU and isinstance(spec, GpuSpec):
        if has_dgpu_need:
            return _OFFICE_DGPU_NEEDED_TIER[spec.tier]
        return 0.15  # discrete GPU unwanted for plain office
    if ctype == ComponentType.CPU and isinstance(spec, CpuSpec):
        if spec.has_igpu:
            return 0.95
        if has_dgpu_need:
            return 0.70  # acceptable when paired with discrete GPU
        return 0.40  # office without iGPU and no dGPU need is bad
    if ctype == ComponentType.RAM and isinstance(spec, RamSpec):
        if spec.capacity_gb >= 16:
            return 0.90
        if spec.capacity_gb >= 8:
            return 0.70
        return 0.40
    if ctype == ComponentType.SSD and isinstance(spec, SsdSpec):
        if spec.interface == Interface.NVME:
            return 0.90
        return 0.70
    return _NEUTRAL


def usage_match_score(component: Component, requirement: UserRequirement) -> float:
    has_dgpu_need = bool(requirement.discrete_gpu_needs)
    if requirement.usage == Usage.GAMING:
        return _gaming_match(component)
    return _office_match(component, has_dgpu_need)
