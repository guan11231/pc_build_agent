from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.enums import (
    CaseSizePref,
    CoolerPreference,
    CpuBrandPref,
    DiscreteGpuNeed,
    GpuBrandPref,
    Usage,
)


class UserRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_twd: int = Field(gt=0, description="Budget upper bound (TWD).")
    usage: Usage
    discrete_gpu_needs: list[DiscreteGpuNeed] = Field(default_factory=list)
    needs_peripherals: bool = False
    cpu_brand_pref: CpuBrandPref = CpuBrandPref.NONE
    gpu_brand_pref: GpuBrandPref = GpuBrandPref.NONE
    prefer_quiet: bool = False
    prefer_low_power: bool = False
    prefer_rgb: bool = False
    case_size_pref: CaseSizePref = CaseSizePref.NONE
    cooler_preference: CoolerPreference = CoolerPreference.AUTO
    raw_input: str
