"""Selection order per (usage, gpu_mode).

  gaming           : GPU → CPU → MB → RAM → PSU → CASE → SSD → COOLER
  office (iGPU)    : CPU → MB → RAM → SSD → PSU → CASE → COOLER
  office (dGPU)    : CPU → MB → RAM → SSD → PSU → CASE → COOLER → GPU
"""

from pc_agent.models.enums import ComponentType, GpuMode, Usage

_GAMING_ORDER: tuple[ComponentType, ...] = (
    ComponentType.GPU,
    ComponentType.CPU,
    ComponentType.MB,
    ComponentType.RAM,
    ComponentType.PSU,
    ComponentType.CASE,
    ComponentType.SSD,
    ComponentType.COOLER,
)

_OFFICE_IGPU_ORDER: tuple[ComponentType, ...] = (
    ComponentType.CPU,
    ComponentType.MB,
    ComponentType.RAM,
    ComponentType.SSD,
    ComponentType.PSU,
    ComponentType.CASE,
    ComponentType.COOLER,
)

_OFFICE_DGPU_ORDER: tuple[ComponentType, ...] = (
    ComponentType.CPU,
    ComponentType.MB,
    ComponentType.RAM,
    ComponentType.SSD,
    ComponentType.PSU,
    ComponentType.CASE,
    ComponentType.COOLER,
    ComponentType.GPU,
)


def selection_order(usage: Usage, gpu_mode: GpuMode) -> list[ComponentType]:
    if usage == Usage.GAMING:
        return list(_GAMING_ORDER)
    if gpu_mode == GpuMode.DISCRETE:
        return list(_OFFICE_DGPU_ORDER)
    # OFFICE + INTEGRATED (or NONE, which we treat the same)
    return list(_OFFICE_IGPU_ORDER)
