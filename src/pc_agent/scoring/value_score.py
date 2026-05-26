"""Value-for-money score per component.

MVP heuristic:
  proxy           — type-specific positive spec proxy (more is better)
  vfm             — proxy normalised by price-per-1k-TWD
  score = vfm / (vfm + reference)

The sigmoid keeps the result in (0, 1):
  vfm == 0          → 0
  vfm == reference  → 0.5
  vfm → ∞           → 1

References are calibrated so typical MVP-tier parts (R5-class CPU, 1080p-tier
GPU, 32 GB DDR5, 1 TB NVMe, mid-tier B650, 750 W Gold PSU, ATX case, tower
cooler) land near 0.5. They are intentionally rough — tunable later.
"""

from pc_agent.models.component import (
    CaseSpec,
    Component,
    CoolerSpec,
    CpuSpec,
    GpuSpec,
    MbSpec,
    PsuSpec,
    RamSpec,
    SsdSpec,
)
from pc_agent.models.enums import ComponentType, GpuTier, Interface

_NEUTRAL = 0.5

_GPU_TIER_WEIGHT: dict[GpuTier, float] = {
    GpuTier.ENTRY: 1.0,
    GpuTier.MID: 2.0,
    GpuTier.HIGH: 3.0,
    GpuTier.FLAGSHIP: 4.5,
}

# Reference vfm per component type, in units of "proxy per 1000 TWD".
_REFERENCE_VFM: dict[ComponentType, float] = {
    ComponentType.CPU: 12.0,
    ComponentType.GPU: 2.0,
    ComponentType.MB: 1.5,
    ComponentType.RAM: 64.0,
    ComponentType.SSD: 800.0,
    ComponentType.PSU: 250.0,
    ComponentType.CASE: 14.0,
    ComponentType.COOLER: 120.0,
}


def _spec_proxy(component: Component) -> float:
    spec = component.spec
    if isinstance(spec, CpuSpec):
        return float(spec.cores * spec.threads)
    if isinstance(spec, GpuSpec):
        return float(spec.vram_gb * _GPU_TIER_WEIGHT[spec.tier])
    if isinstance(spec, MbSpec):
        return float(spec.ram_slots + spec.m2_slots)
    if isinstance(spec, RamSpec):
        return float(spec.capacity_gb * spec.speed_mhz / 1000.0)
    if isinstance(spec, SsdSpec):
        return float(spec.capacity_gb * (2.0 if spec.interface == Interface.NVME else 1.0))
    if isinstance(spec, PsuSpec):
        return float(spec.wattage)
    if isinstance(spec, CaseSpec):
        return float(spec.max_gpu_length_mm / 10.0)
    if isinstance(spec, CoolerSpec):
        return float(spec.tdp_rating_w)
    # Unreachable given the discriminated union.
    return 1.0


def value_score(component: Component, price_twd: int | None) -> float:
    """Return a 0~1 value-for-money score; 0.5 when price is missing."""
    if price_twd is None or price_twd <= 0:
        return _NEUTRAL
    proxy = _spec_proxy(component)
    if proxy <= 0:
        return 0.0
    vfm = proxy / (price_twd / 1000.0)
    reference = _REFERENCE_VFM[component.type]
    return vfm / (vfm + reference)
