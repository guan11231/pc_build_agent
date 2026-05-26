"""Preference-match score: respects user soft preferences without overriding
correctness. Scope (per spec): CPU brand, GPU brand, prefer_low_power,
prefer_quiet, case_size_pref. No relevant preference → 0.5 (neutral).
"""

from pc_agent.models.component import (
    CaseSpec,
    Component,
    CoolerSpec,
    CpuSpec,
    GpuSpec,
)
from pc_agent.models.enums import (
    CaseSizePref,
    ComponentType,
    CpuBrandPref,
    FormFactor,
    GpuBrandPref,
)
from pc_agent.models.requirement import UserRequirement

_NEUTRAL = 0.5
_BRAND_MATCH = 1.0
_BRAND_MISMATCH = 0.2

_CASE_SIZE_TO_FF = {
    CaseSizePref.ITX: FormFactor.ITX,
    CaseSizePref.MATX: FormFactor.MATX,
    CaseSizePref.ATX: FormFactor.ATX,
}


def _clip(v: float) -> float:
    return max(0.0, min(1.0, v))


def _cpu_pref(component: Component, requirement: UserRequirement) -> float:
    assert isinstance(component.spec, CpuSpec)
    score = _NEUTRAL
    pref = requirement.cpu_brand_pref
    if pref != CpuBrandPref.NONE:
        brand = component.brand.lower()
        if pref == CpuBrandPref.INTEL and "intel" in brand:
            score = _BRAND_MATCH
        elif pref == CpuBrandPref.AMD and "amd" in brand:
            score = _BRAND_MATCH
        else:
            score = _BRAND_MISMATCH

    if requirement.prefer_low_power:
        tdp = component.spec.tdp_w
        if tdp <= 65:
            score = (score + 1.0) / 2
        elif tdp >= 125:
            score = (score + 0.2) / 2
    return _clip(score)


def _gpu_pref(component: Component, requirement: UserRequirement) -> float:
    assert isinstance(component.spec, GpuSpec)
    score = _NEUTRAL
    pref = requirement.gpu_brand_pref
    if pref != GpuBrandPref.NONE:
        brand = component.brand.lower()
        if pref == GpuBrandPref.NVIDIA and "nvidia" in brand:
            score = _BRAND_MATCH
        elif pref == GpuBrandPref.AMD and "amd" in brand:
            score = _BRAND_MATCH
        else:
            score = _BRAND_MISMATCH

    if requirement.prefer_low_power:
        tdp = component.spec.tdp_w
        if tdp <= 150:
            score = (score + 1.0) / 2
        elif tdp >= 300:
            score = (score + 0.2) / 2
    return _clip(score)


def _case_pref(component: Component, requirement: UserRequirement) -> float:
    assert isinstance(component.spec, CaseSpec)
    pref = requirement.case_size_pref
    if pref == CaseSizePref.NONE:
        return _NEUTRAL
    wanted = _CASE_SIZE_TO_FF[pref]
    support = component.spec.form_factor_support
    if wanted not in support:
        return _BRAND_MISMATCH
    # Slightly prefer when the wanted size is the case's primary (first listed)
    # form factor — that usually means the case is designed for that size.
    return 1.0 if support[0] == wanted else 0.8


def _cooler_pref(component: Component, requirement: UserRequirement) -> float:
    if not requirement.prefer_quiet:
        return _NEUTRAL
    assert isinstance(component.spec, CoolerSpec)
    noise = component.spec.noise_db
    if noise is None:
        return _NEUTRAL
    if noise < 25:
        return 1.0
    if noise < 30:
        return 0.8
    if noise < 35:
        return 0.6
    return 0.3


def preference_match_score(component: Component, requirement: UserRequirement) -> float:
    ctype = component.type
    if ctype == ComponentType.CPU:
        return _cpu_pref(component, requirement)
    if ctype == ComponentType.GPU:
        return _gpu_pref(component, requirement)
    if ctype == ComponentType.CASE:
        return _case_pref(component, requirement)
    if ctype == ComponentType.COOLER:
        return _cooler_pref(component, requirement)
    # MB / RAM / SSD / PSU: no preference axis in MVP.
    return _NEUTRAL
