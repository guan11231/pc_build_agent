"""Unit tests for the gaming upgrade pass.

Exercises `try_upgrade_pass` directly with controlled mock pools, plus
one end-to-end check on the live greedy → upgrade integration.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import pc_agent.builder as builder_pkg
from pc_agent.builder import build as builder_build
from pc_agent.builder.upgrade import (
    DEFAULT_MAX_ITERATIONS,
    SCORE_TOLERANCE,
    try_upgrade_pass,
)
from pc_agent.models import (
    Build,
    BudgetWarning,
    CaseSpec,
    Component,
    ComponentType,
    CoolerSpec,
    CoolerStatus,
    CpuSpec,
    DiscreteGpuNeed,
    FormFactor,
    GpuMode,
    GpuSpec,
    GpuTier,
    Interface,
    MbSpec,
    PsuSpec,
    RamGen,
    RamSpec,
    ScoredComponent,
    SsdSpec,
    Usage,
    UserRequirement,
)
from pc_agent.compatibility import check_build


# ---------------------------------------------------------------------------
# Component / ScoredComponent factories
# ---------------------------------------------------------------------------

def _cpu(cid, *, socket="AM5", tdp_w=65, has_igpu=False, stock=False, price=6000):
    return Component(
        id=cid, type=ComponentType.CPU, brand="b", model=cid,
        spec=CpuSpec(socket=socket, tdp_w=tdp_w, cores=6, threads=12,
                     has_igpu=has_igpu, stock_cooler_included=stock),
        seed_price_twd=price,
    )


def _gpu(cid, *, tier=GpuTier.MID, tdp_w=200, price=10000, length_mm=270):
    return Component(
        id=cid, type=ComponentType.GPU, brand="b", model=cid,
        spec=GpuSpec(vram_gb=12, tdp_w=tdp_w, length_mm=length_mm,
                     power_connector="12VHPWR", tier=tier),
        seed_price_twd=price,
    )


def _mb(cid, *, socket="AM5", price=4500):
    return Component(
        id=cid, type=ComponentType.MB, brand="b", model=cid,
        spec=MbSpec(socket=socket, form_factor=FormFactor.ATX,
                    ram_gen=RamGen.DDR5, ram_slots=4, m2_slots=2, chipset="B650"),
        seed_price_twd=price,
    )


def _ram(cid, *, capacity_gb=32, price=3000):
    return Component(
        id=cid, type=ComponentType.RAM, brand="b", model=cid,
        spec=RamSpec(gen=RamGen.DDR5, capacity_gb=capacity_gb, speed_mhz=6000, modules=2),
        seed_price_twd=price,
    )


def _ssd(cid, *, capacity_gb=1000, price=2300):
    return Component(
        id=cid, type=ComponentType.SSD, brand="b", model=cid,
        spec=SsdSpec(capacity_gb=capacity_gb, interface=Interface.NVME, read_mb_s=7000),
        seed_price_twd=price,
    )


def _psu(cid, *, wattage=750, price=2800):
    return Component(
        id=cid, type=ComponentType.PSU, brand="b", model=cid,
        spec=PsuSpec(wattage=wattage, efficiency="80+ Gold", modular_bool=True),
        seed_price_twd=price,
    )


def _case(cid, *, price=2500):
    return Component(
        id=cid, type=ComponentType.CASE, brand="b", model=cid,
        spec=CaseSpec(form_factor_support=[FormFactor.ATX, FormFactor.MATX],
                      max_gpu_length_mm=400, max_cooler_height_mm=170),
        seed_price_twd=price,
    )


def _cooler(cid, *, price=1500):
    return Component(
        id=cid, type=ComponentType.COOLER, brand="b", model=cid,
        spec=CoolerSpec(socket_support=["AM4", "AM5", "LGA1700"],
                        tdp_rating_w=180, height_mm=158, noise_db=27.5),
        seed_price_twd=price,
    )


def _scored(component: Component, total: float = 0.7) -> ScoredComponent:
    return ScoredComponent(
        component=component,
        value_score=0.5, usage_match_score=0.7, forum_score=0.5,
        budget_fit_score=0.7, preference_match_score=0.5,
        total_score=total,
    )


def _gaming_req(budget=50000) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget, usage=Usage.GAMING, raw_input="x",
    )


def _office_req(budget=30000, dgpu_needs=None) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget, usage=Usage.OFFICE,
        discrete_gpu_needs=dgpu_needs or [],
        raw_input="x",
    )


def _build_low_util(*, cpu, gpu, mb, ram, ssd, psu, case, total, budget) -> Build:
    """Create a Build directly with given components, in LOW_UTILIZATION."""
    items: dict[ComponentType, Component | None] = {
        ComponentType.CPU: cpu,
        ComponentType.GPU: gpu,
        ComponentType.MB: mb,
        ComponentType.RAM: ram,
        ComponentType.SSD: ssd,
        ComponentType.PSU: psu,
        ComponentType.CASE: case,
        ComponentType.COOLER: None,
    }
    actual_total = sum((c.seed_price_twd or 0) for c in items.values() if c is not None)
    assert actual_total == total, f"price sum {actual_total} != declared {total}"
    return Build(
        items=items,
        gpu_mode=GpuMode.DISCRETE if gpu is not None else GpuMode.INTEGRATED,
        cooler_status=CoolerStatus.STOCK_INCLUDED,
        total_price_twd=total,
        budget_utilization=min(1.0, total / budget),
        budget_warning=(
            BudgetWarning.LOW_UTILIZATION if total < budget * 0.85 else BudgetWarning.NONE
        ),
    )


# ---------------------------------------------------------------------------
# Test 1: gaming low util → tries GPU upgrade
# ---------------------------------------------------------------------------

def test_gaming_low_util_upgrades_gpu():
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)  # plenty of headroom
    case = _case("case_x", price=2000)
    gpu_old = _gpu("gpu_mid", tier=GpuTier.MID, tdp_w=150, price=8000)
    gpu_new = _gpu("gpu_high", tier=GpuTier.HIGH, tdp_w=200, price=18000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu_old, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=27500, budget=50000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu_new, 0.65), _scored(gpu_old, 0.70)],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    compat = check_build(build)
    assert not compat.has_critical_error

    new_build, _new_compat, notes = try_upgrade_pass(
        build=build, compat_report=compat, requirement=_gaming_req(50000),
        candidate_pool=pool,
    )
    assert new_build.items[ComponentType.GPU].id == "gpu_high"
    assert new_build.total_price_twd > build.total_price_twd
    assert any("gpu" in n.lower() and "gpu_high" in n for n in notes)


# ---------------------------------------------------------------------------
# Test 2 & 3: upgrade stays within budget and keeps compatibility
# ---------------------------------------------------------------------------

def test_upgrade_stays_within_budget_and_compatibility(seeded_pool_ctx=None):
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu_old = _gpu("gpu_mid", tdp_w=150, price=8000)
    gpu_new = _gpu("gpu_high", tier=GpuTier.HIGH, tdp_w=200, price=18000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu_old, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=27500, budget=50000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu_new, 0.65), _scored(gpu_old, 0.70)],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    req = _gaming_req(50000)
    new_build, new_compat, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=req, candidate_pool=pool,
    )
    assert new_build.total_price_twd <= req.budget_twd
    assert not new_compat.has_critical_error


# ---------------------------------------------------------------------------
# Test 4: GPU upgrade that would starve PSU triggers a supporting PSU upgrade
# ---------------------------------------------------------------------------

def test_gpu_upgrade_triggers_supporting_psu_upgrade():
    cpu = _cpu("cpu_x", tdp_w=65, price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    case = _case("case_x", price=2000)
    psu_small = _psu("psu_small", wattage=450, price=1800)  # barely enough now
    psu_large = _psu("psu_large", wattage=850, price=3000)
    gpu_old = _gpu("gpu_mid", tdp_w=150, price=8000)
    gpu_new = _gpu("gpu_flag", tier=GpuTier.FLAGSHIP, tdp_w=450, price=20000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu_old, mb=mb, ram=ram, ssd=ssd, psu=psu_small, case=case,
        total=26300, budget=60000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu_new, 0.65), _scored(gpu_old, 0.70)],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu_large, 0.65), _scored(psu_small, 0.70)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, new_compat, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(60000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.GPU].id == "gpu_flag"
    assert new_build.items[ComponentType.PSU].id == "psu_large"
    assert not new_compat.has_critical_error
    # Note must mention both the GPU upgrade and the supporting PSU change.
    joined = "\n".join(notes).lower()
    assert "gpu_flag" in joined
    assert "psu" in joined


# ---------------------------------------------------------------------------
# Test 5: GPU upgrade candidate would blow the budget → skipped
# ---------------------------------------------------------------------------

def test_gpu_upgrade_skipped_when_over_budget():
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu_old = _gpu("gpu_mid", tdp_w=150, price=8000)
    gpu_huge = _gpu("gpu_huge", tier=GpuTier.FLAGSHIP, tdp_w=450, price=40000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu_old, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=27500, budget=35000,  # only 7500 headroom; gpu_huge is 32k more
    )
    pool = {
        ComponentType.GPU: [_scored(gpu_huge, 0.65), _scored(gpu_old, 0.70)],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, _new_compat, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(35000), candidate_pool=pool,
    )
    # Over-budget candidate is skipped; with no other candidates, no upgrade happens.
    assert new_build.items[ComponentType.GPU].id == "gpu_mid"
    assert new_build.total_price_twd <= 35000
    assert any("no legal upgrade" in n.lower() for n in notes)


# ---------------------------------------------------------------------------
# Test 6: GPU exhausted → tries CPU
# ---------------------------------------------------------------------------

def test_falls_back_to_cpu_when_gpu_cannot_be_upgraded():
    cpu_old = _cpu("cpu_old", price=6000)
    cpu_new = _cpu("cpu_new", price=12000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu = _gpu("gpu_mid", tdp_w=150, price=8000)

    build = _build_low_util(
        cpu=cpu_old, gpu=gpu, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=27500, budget=50000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu)],  # No GPU upgrade available.
        ComponentType.CPU: [_scored(cpu_new, 0.65), _scored(cpu_old, 0.70)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.CPU].id == "cpu_new"
    assert any("cpu" in n.lower() and "cpu_new" in n for n in notes)


# ---------------------------------------------------------------------------
# Test 7: CPU upgrade with incompatible socket is skipped (no invalid build)
# ---------------------------------------------------------------------------

def test_cpu_upgrade_with_incompatible_socket_is_skipped():
    cpu_old = _cpu("cpu_am5", socket="AM5", price=6000)
    cpu_lga = _cpu("cpu_lga", socket="LGA1700", price=12000)
    cpu_am5_pricier = _cpu("cpu_am5_pricier", socket="AM5", price=9000)
    mb = _mb("mb_am5", socket="AM5", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu = _gpu("gpu_mid", tdp_w=150, price=8000)

    build = _build_low_util(
        cpu=cpu_old, gpu=gpu, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=27500, budget=50000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu)],  # no GPU upgrade
        # LGA1700 listed first (more expensive); AM5 alternative second.
        ComponentType.CPU: [
            _scored(cpu_lga, 0.65),
            _scored(cpu_am5_pricier, 0.65),
            _scored(cpu_old, 0.70),
        ],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, new_compat, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50000), candidate_pool=pool,
    )
    # LGA CPU was skipped (compat would fail); AM5 alternative is selected.
    assert new_build.items[ComponentType.CPU].id == "cpu_am5_pricier"
    assert not new_compat.has_critical_error


# ---------------------------------------------------------------------------
# Test 8: RAM / SSD only tried after GPU + CPU have nowhere to go
# ---------------------------------------------------------------------------

def test_ram_ssd_only_after_gpu_cpu_exhausted():
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram_old = _ram("ram_old", price=2500)
    ram_new = _ram("ram_new", price=4500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu = _gpu("gpu_mid", tdp_w=150, price=8000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu, mb=mb, ram=ram_old, ssd=ssd, psu=psu, case=case,
        total=27500, budget=50000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu)],   # nothing to upgrade
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram_new, 0.65), _scored(ram_old, 0.70)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.RAM].id == "ram_new"
    assert any("ram" in n.lower() for n in notes)


# ---------------------------------------------------------------------------
# Test 9: office iGPU low util → no upgrade pass, just an explanatory note
# ---------------------------------------------------------------------------

def test_office_igpu_skips_upgrade_pass():
    cpu = _cpu("cpu_igpu", has_igpu=True, stock=True, price=4000)
    mb = _mb("mb_x", price=3000)
    ram = _ram("ram_x", price=1500)
    ssd = _ssd("ssd_x", price=1500)
    psu = _psu("psu_x", wattage=550, price=1500)
    case = _case("case_x", price=1500)

    items: dict[ComponentType, Component | None] = {
        ComponentType.CPU: cpu, ComponentType.MB: mb, ComponentType.RAM: ram,
        ComponentType.SSD: ssd, ComponentType.PSU: psu, ComponentType.CASE: case,
        ComponentType.GPU: None, ComponentType.COOLER: None,
    }
    total = sum((c.seed_price_twd or 0) for c in items.values() if c is not None)
    build = Build(
        items=items, gpu_mode=GpuMode.INTEGRATED,
        cooler_status=CoolerStatus.STOCK_INCLUDED,
        total_price_twd=total, budget_utilization=total / 30000,
        budget_warning=BudgetWarning.LOW_UTILIZATION,
    )
    pool = {
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.GPU: [_scored(_gpu("gpu_extra", price=15000), 0.65)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_office_req(30000), candidate_pool=pool,
    )
    # Build is unchanged.
    assert new_build.total_price_twd == total
    assert new_build.items[ComponentType.GPU] is None
    assert any("office" in n.lower() for n in notes)


# ---------------------------------------------------------------------------
# Test 10: office dGPU low util → no upgrade pass
# ---------------------------------------------------------------------------

def test_office_dgpu_low_util_skips_upgrade_pass():
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=550, price=2000)
    case = _case("case_x", price=2000)
    gpu_old = _gpu("gpu_old", tdp_w=150, price=8000)
    gpu_new = _gpu("gpu_new", tdp_w=200, price=18000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu_old, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=26500, budget=60000,
    )
    pool = {
        ComponentType.GPU: [_scored(gpu_new, 0.65), _scored(gpu_old, 0.70)],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    req = _office_req(60000, dgpu_needs=[DiscreteGpuNeed.VIDEO_EDITING])
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=req, candidate_pool=pool,
    )
    assert new_build.items[ComponentType.GPU].id == "gpu_old"  # untouched
    assert any("office" in n.lower() for n in notes)


# ---------------------------------------------------------------------------
# Test 11: gaming build already ≥ 0.85 utilisation → no upgrade pass
# ---------------------------------------------------------------------------

def test_gaming_at_or_above_threshold_skips_upgrade_pass():
    cpu = _cpu("cpu_x", price=10000)
    mb = _mb("mb_x", price=5000)
    ram = _ram("ram_x", price=3500)
    ssd = _ssd("ssd_x", price=4500)
    psu = _psu("psu_x", wattage=850, price=3500)
    case = _case("case_x", price=2500)
    gpu_old = _gpu("gpu_old", tdp_w=200, price=15000)
    gpu_new = _gpu("gpu_new", tdp_w=220, price=22000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu_old, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=44000, budget=50000,  # 88% utilization — no need to upgrade
    )
    # The fixture sets budget_warning correctly based on the threshold.
    assert build.budget_warning is BudgetWarning.NONE

    pool = {
        ComponentType.GPU: [_scored(gpu_new, 0.65), _scored(gpu_old, 0.70)],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50000), candidate_pool=pool,
    )
    assert new_build.total_price_twd == build.total_price_twd
    assert notes == []


# ---------------------------------------------------------------------------
# Test 12: no legal upgrade → original build preserved + note
# ---------------------------------------------------------------------------

def test_no_legal_upgrade_preserves_build_with_note():
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu = _gpu("gpu_mid", tdp_w=150, price=8000)

    build = _build_low_util(
        cpu=cpu, gpu=gpu, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=27500, budget=50000,
    )
    # Pool only contains the current parts — nothing upgradable anywhere.
    pool = {
        ct: [_scored(comp)] for ct, comp in [
            (ComponentType.GPU, gpu), (ComponentType.CPU, cpu),
            (ComponentType.MB, mb), (ComponentType.RAM, ram),
            (ComponentType.SSD, ssd), (ComponentType.PSU, psu),
            (ComponentType.CASE, case),
        ]
    }
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50000), candidate_pool=pool,
    )
    assert new_build.total_price_twd == build.total_price_twd
    assert any("no legal upgrade" in n.lower() for n in notes)


# ---------------------------------------------------------------------------
# Test 13: max 5 iterations enforced (no infinite loop)
# ---------------------------------------------------------------------------

def test_upgrade_pass_bounded_by_max_iterations():
    """Construct a chain of components where each iteration could upgrade the
    GPU one tier higher; the pass should still stop at DEFAULT_MAX_ITERATIONS."""
    cpu = _cpu("cpu_x", price=4000)
    mb = _mb("mb_x", price=3000)
    ram = _ram("ram_x", price=2000)
    ssd = _ssd("ssd_x", price=1500)
    psu = _psu("psu_x", wattage=1000, price=3000)  # huge PSU, no shortfall ever
    case = _case("case_x", price=1500)

    gpus = [
        _gpu(f"gpu_step_{i}", tier=GpuTier.MID, tdp_w=150,
             price=5000 + i * 1500)
        for i in range(20)  # twenty stepping-stones
    ]
    build = _build_low_util(
        cpu=cpu, gpu=gpus[0], mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=20000, budget=200000,  # enormous budget so threshold isn't a stop reason
    )
    # Budget 200000 isn't allowed by the orchestrator, but try_upgrade_pass
    # doesn't care about that — it only cares about the gap to threshold.
    # We override budget_warning to LOW_UTILIZATION manually since the helper
    # already does so when total < budget*0.85.
    assert build.budget_warning is BudgetWarning.LOW_UTILIZATION

    pool = {
        ComponentType.GPU: [_scored(g, 0.65) for g in gpus],
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(200000), candidate_pool=pool,
    )
    # Each successful iteration leaves one upgrade note. We may also see a
    # "reached max iterations" terminator. Bound: ≤ DEFAULT_MAX_ITERATIONS
    # successful upgrades + at most one terminator note.
    success_notes = [n for n in notes if n.lower().startswith("upgraded")]
    assert len(success_notes) <= DEFAULT_MAX_ITERATIONS
    # Budget never exceeded.
    assert new_build.total_price_twd <= 200000


# ---------------------------------------------------------------------------
# Test 14: end-to-end CLI/orchestrator improvement on the real seed pool
# ---------------------------------------------------------------------------

def test_seed_pool_gaming_50k_utilization_improves(tmp_path):
    """Sanity check using a freshly seeded DB. Gaming 50k should now reach
    >= 85% utilisation, OR include an explicit no-upgrade note if the seed
    pool genuinely lacks options."""
    from pc_agent.agents.researcher import research
    from pc_agent.db import Repository, seed_db
    from pc_agent.orchestrator import recommend

    db = tmp_path / "e2e.db"
    seed_db(db)
    repo = Repository(db)
    try:
        req = _gaming_req(50000)
        report = recommend(req, repo)
    finally:
        repo.close()

    if report.build.budget_utilization >= 0.85:
        assert report.build.upgrade_notes, "upgrade pass should leave at least one note"
        # At least one entry describes an actual upgrade.
        assert any(
            n.lower().startswith("upgraded") for n in report.build.upgrade_notes
        )
    else:
        # Utilisation didn't reach target — that's only acceptable if the
        # pass said so explicitly.
        assert report.build.upgrade_notes
        assert any(
            "no legal upgrade" in n.lower() or "max iterations" in n.lower()
            for n in report.build.upgrade_notes
        )


# ---------------------------------------------------------------------------
# Test 15: builder/upgrade has no forbidden imports
# ---------------------------------------------------------------------------

def test_builder_upgrade_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.db",
        "pc_agent.llm",
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.background",
        "pc_agent.forum_pipeline",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
    )
    upgrade_path = Path(builder_pkg.__file__).parent / "upgrade.py"
    text = upgrade_path.read_text(encoding="utf-8")
    offenders = [
        needle for needle in forbidden
        if f"import {needle}" in text or f"from {needle}" in text
    ]
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# Extra: end-to-end through builder_build (not just try_upgrade_pass)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Non-regression guards (safety fix)
# ---------------------------------------------------------------------------

def _basic_low_util_build(*, gpu=None, cpu=None, ram=None, ssd=None,
                         budget=50_000, total_override=None) -> tuple[Build, dict]:
    """Build a low-utilisation gaming Build plus a pool with a single fixed
    "do not upgrade" baseline for everything except the slot we're testing.
    Callers pass `gpu=` (or cpu/ram/ssd) to override the slot under test."""
    cpu = cpu or _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = ram or _ram("ram_x", price=2500)
    ssd = ssd or _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu = gpu or _gpu("gpu_old", tier=GpuTier.MID, tdp_w=150, price=8000)
    build = _build_low_util(
        cpu=cpu, gpu=gpu, mb=mb, ram=ram, ssd=ssd, psu=psu, case=case,
        total=total_override or (cpu.seed_price_twd + gpu.seed_price_twd + mb.seed_price_twd
                                 + ram.seed_price_twd + ssd.seed_price_twd
                                 + psu.seed_price_twd + case.seed_price_twd),
        budget=budget,
    )
    pool_skeleton = {
        ComponentType.CPU: [_scored(cpu)],
        ComponentType.GPU: [_scored(gpu)],
        ComponentType.MB: [_scored(mb)],
        ComponentType.RAM: [_scored(ram)],
        ComponentType.SSD: [_scored(ssd)],
        ComponentType.PSU: [_scored(psu)],
        ComponentType.CASE: [_scored(case)],
    }
    return build, pool_skeleton


def test_gpu_lower_tier_but_higher_price_is_rejected():
    old_gpu = _gpu("gpu_high", tier=GpuTier.HIGH, tdp_w=200, price=15000)
    weaker_pricier = _gpu("gpu_mid_pricier", tier=GpuTier.MID, tdp_w=200, price=18000)
    build, pool = _basic_low_util_build(gpu=old_gpu, budget=50_000)
    pool[ComponentType.GPU] = [_scored(weaker_pricier, 0.7), _scored(old_gpu, 0.7)]
    new_build, _, notes = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.GPU].id == "gpu_high"
    assert any("no legal upgrade" in n.lower() for n in notes)


def test_gpu_same_tier_but_lower_vram_is_rejected():
    old_gpu = _gpu("gpu_12g", tier=GpuTier.HIGH, tdp_w=200, price=15000)
    weaker = _gpu("gpu_8g", tier=GpuTier.HIGH, tdp_w=200, price=18000)
    weaker.spec.__dict__["vram_gb"] = 8  # via pydantic? — easier: build fresh
    weaker = Component(
        id="gpu_8g", type=ComponentType.GPU, brand="b", model="gpu_8g",
        spec=GpuSpec(vram_gb=8, tdp_w=200, length_mm=270,
                     power_connector="12VHPWR", tier=GpuTier.HIGH),
        seed_price_twd=18000,
    )
    build, pool = _basic_low_util_build(gpu=old_gpu, budget=50_000)
    pool[ComponentType.GPU] = [_scored(weaker, 0.7), _scored(old_gpu, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.GPU].id == "gpu_12g"


def test_gpu_higher_tier_with_more_vram_is_accepted():
    old_gpu = _gpu("gpu_mid_8g", tier=GpuTier.MID, tdp_w=150, price=10000)
    better = _gpu("gpu_high_12g", tier=GpuTier.HIGH, tdp_w=200, price=18000)
    build, pool = _basic_low_util_build(gpu=old_gpu, budget=50_000)
    pool[ComponentType.GPU] = [_scored(better, 0.7), _scored(old_gpu, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.GPU].id == "gpu_high_12g"


def test_cpu_with_much_fewer_threads_is_rejected_even_when_pricier():
    # old: 6 cores / 12 threads → perf 72. New: 4 cores / 4 threads → perf 16. 16 < 0.9*72 → reject.
    old_cpu = Component(
        id="cpu_strong", type=ComponentType.CPU, brand="b", model="cpu_strong",
        spec=CpuSpec(socket="AM5", tdp_w=65, cores=6, threads=12,
                     has_igpu=False, stock_cooler_included=False),
        seed_price_twd=6000,
    )
    weaker = Component(
        id="cpu_pricey_weak", type=ComponentType.CPU, brand="b", model="cpu_pricey_weak",
        spec=CpuSpec(socket="AM5", tdp_w=125, cores=4, threads=4,
                     has_igpu=False, stock_cooler_included=False),
        seed_price_twd=9000,
    )
    build, pool = _basic_low_util_build(cpu=old_cpu, budget=50_000)
    pool[ComponentType.CPU] = [_scored(weaker, 0.7), _scored(old_cpu, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.CPU].id == "cpu_strong"


def test_ram_lower_capacity_pricier_is_rejected():
    old_ram = _ram("ram_32g", capacity_gb=32, price=3000)
    weaker = _ram("ram_16g_pricey", capacity_gb=16, price=4000)
    build, pool = _basic_low_util_build(ram=old_ram, budget=50_000)
    pool[ComponentType.RAM] = [_scored(weaker, 0.7), _scored(old_ram, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.RAM].id == "ram_32g"


def test_ram_same_capacity_slower_speed_is_rejected():
    old_ram = Component(
        id="ram_fast", type=ComponentType.RAM, brand="b", model="ram_fast",
        spec=RamSpec(gen=RamGen.DDR5, capacity_gb=32, speed_mhz=6000, modules=2),
        seed_price_twd=3000,
    )
    slower_pricier = Component(
        id="ram_slow_pricey", type=ComponentType.RAM, brand="b", model="ram_slow_pricey",
        spec=RamSpec(gen=RamGen.DDR5, capacity_gb=32, speed_mhz=4800, modules=2),
        seed_price_twd=4500,
    )
    build, pool = _basic_low_util_build(ram=old_ram, budget=50_000)
    pool[ComponentType.RAM] = [_scored(slower_pricier, 0.7), _scored(old_ram, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.RAM].id == "ram_fast"


def test_ram_bigger_capacity_compensates_for_slightly_slower_speed():
    old_ram = Component(
        id="ram_32g_fast", type=ComponentType.RAM, brand="b", model="ram_32g_fast",
        spec=RamSpec(gen=RamGen.DDR5, capacity_gb=32, speed_mhz=6000, modules=2),
        seed_price_twd=3000,
    )
    bigger_slower = Component(
        id="ram_64g_slower", type=ComponentType.RAM, brand="b", model="ram_64g_slower",
        spec=RamSpec(gen=RamGen.DDR5, capacity_gb=64, speed_mhz=5600, modules=2),
        seed_price_twd=6500,
    )
    build, pool = _basic_low_util_build(ram=old_ram, budget=80_000)
    pool[ComponentType.RAM] = [_scored(bigger_slower, 0.7), _scored(old_ram, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(80_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.RAM].id == "ram_64g_slower"


def test_ssd_smaller_capacity_pricier_is_rejected():
    old_ssd = _ssd("ssd_1tb", capacity_gb=1000, price=2300)
    smaller_pricier = _ssd("ssd_500g_pricey", capacity_gb=500, price=4000)
    build, pool = _basic_low_util_build(ssd=old_ssd, budget=50_000)
    pool[ComponentType.SSD] = [_scored(smaller_pricier, 0.7), _scored(old_ssd, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.SSD].id == "ssd_1tb"


def test_ssd_same_capacity_slower_is_rejected():
    old_ssd = Component(
        id="ssd_fast", type=ComponentType.SSD, brand="b", model="ssd_fast",
        spec=SsdSpec(capacity_gb=1000, interface=Interface.NVME, read_mb_s=7000),
        seed_price_twd=2300,
    )
    slower_pricier = Component(
        id="ssd_slow_pricey", type=ComponentType.SSD, brand="b", model="ssd_slow_pricey",
        spec=SsdSpec(capacity_gb=1000, interface=Interface.NVME, read_mb_s=3500),
        seed_price_twd=3000,
    )
    build, pool = _basic_low_util_build(ssd=old_ssd, budget=50_000)
    pool[ComponentType.SSD] = [_scored(slower_pricier, 0.7), _scored(old_ssd, 0.7)]
    new_build, _, _ = try_upgrade_pass(
        build=build, compat_report=check_build(build),
        requirement=_gaming_req(50_000), candidate_pool=pool,
    )
    assert new_build.items[ComponentType.SSD].id == "ssd_fast"


def test_builder_build_invokes_upgrade_pass_for_gaming_low_util():
    """Smoke-check that builder.build returns upgrade notes when the greedy
    result triggers the upgrade pass."""
    cpu = _cpu("cpu_x", price=6000)
    mb = _mb("mb_x", price=4000)
    ram = _ram("ram_x", price=2500)
    ssd = _ssd("ssd_x", price=2000)
    psu = _psu("psu_x", wattage=850, price=3000)
    case = _case("case_x", price=2000)
    gpu_old = _gpu("gpu_mid", tdp_w=150, price=8000)
    gpu_new = _gpu("gpu_high", tier=GpuTier.HIGH, tdp_w=200, price=18000)
    cooler = _cooler("cooler_x", price=1500)

    pool = {
        ComponentType.GPU: [_scored(gpu_old, 0.80), _scored(gpu_new, 0.75)],
        ComponentType.CPU: [_scored(cpu, 0.7)],
        ComponentType.MB: [_scored(mb, 0.6)],
        ComponentType.RAM: [_scored(ram, 0.7)],
        ComponentType.SSD: [_scored(ssd, 0.7)],
        ComponentType.PSU: [_scored(psu, 0.6)],
        ComponentType.CASE: [_scored(case, 0.6)],
        ComponentType.COOLER: [_scored(cooler, 0.6)],
    }
    result_build, result_compat = builder_build(_gaming_req(50000), pool)
    assert result_build.upgrade_notes  # not empty
    # Initial greedy picked gpu_old; upgrade pass should have swapped to gpu_high
    # (or noted no legal upgrade if score tolerance blocks it).
    assert not result_compat.has_critical_error
