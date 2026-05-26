"""PSU sizing formula.

  required_psu_w = max(cpu_tdp + gpu_tdp + 100, (cpu_tdp + gpu_tdp) * 1.3)

When the build has no discrete GPU (gpu_mode == integrated / none or the GPU
component is None), gpu_tdp_w is 0.
"""

from pc_agent.models.component import Component, GpuSpec
from pc_agent.models.enums import GpuMode


def required_psu_wattage(cpu_tdp_w: int, gpu_tdp_w: int) -> float:
    total = cpu_tdp_w + gpu_tdp_w
    return max(float(total + 100), total * 1.3)


def effective_gpu_tdp(gpu: Component | None, gpu_mode: GpuMode) -> int:
    if gpu is None or gpu_mode in (GpuMode.INTEGRATED, GpuMode.NONE):
        return 0
    assert isinstance(gpu.spec, GpuSpec)
    return gpu.spec.tdp_w
