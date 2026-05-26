"""Unit tests for the Builder greedy algorithm.

Covers the 16 cases in the spec:

   1  gaming selection order
   2  office iGPU selection order
   3  office dGPU selection order
   4  gaming build from mock pool
   5  office iGPU: no GPU component, gpu_mode=integrated
   6  office dGPU: GPU selected when discrete_gpu_needs present
   7  cooler: stock_included when CPU stock=true and TDP≤65
   8  cooler: independent when CPU has no stock cooler or TDP>65
   9  cooler: independent needed but pool empty → failure
  10  PSU formula correct
  11  total_price ≤ budget always
  12  office low utilisation → marked LOW_UTILIZATION, not failed
  13  gaming over-budget → downgrade attempted
  14  socket mismatch → swap MB or CPU, no invalid build returned
  15  infeasible candidate pool → clear BuilderError, no crash
  16  builder package has no forbidden imports
"""

from pathlib import Path

import pytest

import pc_agent.builder as builder_pkg
from pc_agent.builder import (
    BuilderError,
    CoolerDecisionError,
    build,
    decide_cooler,
    required_psu_wattage,
    selection_order,
)
from pc_agent.models import (
    CaseSpec,
    Component,
    ComponentType,
    CoolerPreference,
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
from pc_agent.models.enums import BudgetWarning


# ---------------------------------------------------------------------------
# Component factories
# ---------------------------------------------------------------------------

def _cpu(
    *,
    cid="cpu_x",
    socket="AM5",
    tdp_w=65,
    cores=6,
    threads=12,
    has_igpu=False,
    stock_cooler_included=False,
    price=6000,
) -> Component:
    return Component(
        id=cid,
        type=ComponentType.CPU,
        brand="b",
        model="m",
        spec=CpuSpec(
            socket=socket,
            tdp_w=tdp_w,
            cores=cores,
            threads=threads,
            has_igpu=has_igpu,
            stock_cooler_included=stock_cooler_included,
        ),
        seed_price_twd=price,
    )


def _gpu(
    *,
    cid="gpu_x",
    tier=GpuTier.HIGH,
    vram_gb=12,
    tdp_w=200,
    length_mm=270,
    price=18000,
) -> Component:
    return Component(
        id=cid,
        type=ComponentType.GPU,
        brand="b",
        model="m",
        spec=GpuSpec(
            vram_gb=vram_gb,
            tdp_w=tdp_w,
            length_mm=length_mm,
            power_connector="12VHPWR",
            tier=tier,
        ),
        seed_price_twd=price,
    )


def _mb(
    *,
    cid="mb_x",
    socket="AM5",
    form_factor=FormFactor.ATX,
    ram_gen=RamGen.DDR5,
    ram_slots=4,
    price=4500,
) -> Component:
    return Component(
        id=cid,
        type=ComponentType.MB,
        brand="b",
        model="m",
        spec=MbSpec(
            socket=socket,
            form_factor=form_factor,
            ram_gen=ram_gen,
            ram_slots=ram_slots,
            m2_slots=2,
            chipset="B650",
        ),
        seed_price_twd=price,
    )


def _ram(*, cid="ram_x", gen=RamGen.DDR5, modules=2, capacity_gb=32, price=2800) -> Component:
    return Component(
        id=cid,
        type=ComponentType.RAM,
        brand="b",
        model="m",
        spec=RamSpec(gen=gen, capacity_gb=capacity_gb, speed_mhz=6000, modules=modules),
        seed_price_twd=price,
    )


def _ssd(*, cid="ssd_x", capacity_gb=1000, iface=Interface.NVME, price=2500) -> Component:
    return Component(
        id=cid,
        type=ComponentType.SSD,
        brand="b",
        model="m",
        spec=SsdSpec(capacity_gb=capacity_gb, interface=iface, read_mb_s=7000),
        seed_price_twd=price,
    )


def _psu(*, cid="psu_x", wattage=750, price=3000) -> Component:
    return Component(
        id=cid,
        type=ComponentType.PSU,
        brand="b",
        model="m",
        spec=PsuSpec(wattage=wattage, efficiency="80+ Gold", modular_bool=True),
        seed_price_twd=price,
    )


def _case(*, cid="case_x", form_factor_support=None, price=2500) -> Component:
    return Component(
        id=cid,
        type=ComponentType.CASE,
        brand="b",
        model="m",
        spec=CaseSpec(
            form_factor_support=form_factor_support or [FormFactor.ATX, FormFactor.MATX],
            max_gpu_length_mm=360,
            max_cooler_height_mm=165,
        ),
        seed_price_twd=price,
    )


def _cooler(*, cid="cooler_x", tdp_rating_w=180, noise_db=27.5, price=1500) -> Component:
    return Component(
        id=cid,
        type=ComponentType.COOLER,
        brand="b",
        model="m",
        spec=CoolerSpec(
            socket_support=["AM4", "AM5", "LGA1700"],
            tdp_rating_w=tdp_rating_w,
            height_mm=158,
            noise_db=noise_db,
        ),
        seed_price_twd=price,
    )


def _scored(component: Component, total: float = 0.5) -> ScoredComponent:
    return ScoredComponent(
        component=component,
        value_score=0.5,
        usage_match_score=0.5,
        forum_score=0.5,
        budget_fit_score=0.5,
        preference_match_score=0.5,
        total_score=total,
    )


def _pool(*scored: ScoredComponent) -> dict[ComponentType, list[ScoredComponent]]:
    pool: dict[ComponentType, list[ScoredComponent]] = {}
    for sc in scored:
        pool.setdefault(sc.component.type, []).append(sc)
    return pool


def _req(
    *,
    usage: Usage = Usage.GAMING,
    budget: int = 50000,
    discrete_gpu_needs=None,
    cooler_preference: CoolerPreference = CoolerPreference.AUTO,
) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget,
        usage=usage,
        discrete_gpu_needs=discrete_gpu_needs or [],
        cooler_preference=cooler_preference,
        raw_input="x",
    )


# ===========================================================================
# 1, 2, 3  Selection order
# ===========================================================================

def test_1_gaming_selection_order():
    assert selection_order(Usage.GAMING, GpuMode.DISCRETE) == [
        ComponentType.GPU,
        ComponentType.CPU,
        ComponentType.MB,
        ComponentType.RAM,
        ComponentType.PSU,
        ComponentType.CASE,
        ComponentType.SSD,
        ComponentType.COOLER,
    ]


def test_2_office_igpu_selection_order():
    assert selection_order(Usage.OFFICE, GpuMode.INTEGRATED) == [
        ComponentType.CPU,
        ComponentType.MB,
        ComponentType.RAM,
        ComponentType.SSD,
        ComponentType.PSU,
        ComponentType.CASE,
        ComponentType.COOLER,
    ]


def test_3_office_dgpu_selection_order():
    assert selection_order(Usage.OFFICE, GpuMode.DISCRETE) == [
        ComponentType.CPU,
        ComponentType.MB,
        ComponentType.RAM,
        ComponentType.SSD,
        ComponentType.PSU,
        ComponentType.CASE,
        ComponentType.COOLER,
        ComponentType.GPU,
    ]


# ===========================================================================
# 4  Gaming build from mock pool
# ===========================================================================

def test_4_gaming_build_produces_complete_build():
    cpu = _cpu(socket="AM5", tdp_w=65)
    gpu = _gpu(tdp_w=200, price=18000)
    mb = _mb(socket="AM5", form_factor=FormFactor.ATX, ram_gen=RamGen.DDR5, ram_slots=4)
    ram = _ram(gen=RamGen.DDR5, modules=2)
    psu = _psu(wattage=750)
    case = _case(form_factor_support=[FormFactor.ATX])
    ssd = _ssd()
    cooler = _cooler()

    pool = _pool(
        _scored(cpu, 0.8), _scored(gpu, 0.85), _scored(mb, 0.7),
        _scored(ram, 0.75), _scored(psu, 0.7), _scored(case, 0.6),
        _scored(ssd, 0.7), _scored(cooler, 0.65),
    )
    req = _req(usage=Usage.GAMING, budget=50000)

    b, rep = build(req, pool)

    assert b.gpu_mode is GpuMode.DISCRETE
    assert b.items[ComponentType.CPU] is cpu
    assert b.items[ComponentType.GPU] is gpu
    assert b.items[ComponentType.MB] is mb
    assert b.items[ComponentType.RAM] is ram
    assert b.items[ComponentType.PSU] is psu
    assert b.items[ComponentType.CASE] is case
    assert b.items[ComponentType.SSD] is ssd
    assert b.items[ComponentType.COOLER] is cooler  # CPU has no stock cooler
    assert b.cooler_status is CoolerStatus.INDEPENDENT
    assert rep.has_critical_error is False


# ===========================================================================
# 5  Office iGPU: no GPU component, gpu_mode=integrated
# ===========================================================================

def test_5_office_igpu_excludes_discrete_gpu():
    cpu = _cpu(socket="AM5", has_igpu=True, tdp_w=65, stock_cooler_included=True, price=8000)
    mb = _mb()
    ram = _ram()
    psu = _psu(wattage=550, price=2000)
    case = _case()
    ssd = _ssd()

    # Pool intentionally includes a discrete GPU candidate to verify it is not selected.
    distractor_gpu = _gpu(cid="gpu_distractor")

    pool = _pool(
        _scored(cpu, 0.9), _scored(mb, 0.7), _scored(ram, 0.75),
        _scored(psu, 0.7), _scored(case, 0.6), _scored(ssd, 0.7),
        _scored(distractor_gpu, 0.95),
    )
    req = _req(usage=Usage.OFFICE, budget=30000)

    b, rep = build(req, pool)

    assert b.gpu_mode is GpuMode.INTEGRATED
    assert b.items[ComponentType.GPU] is None
    assert b.cooler_status is CoolerStatus.STOCK_INCLUDED
    assert b.items[ComponentType.COOLER] is None
    assert rep.has_critical_error is False


# ===========================================================================
# 6  Office dGPU: with discrete_gpu_needs, GPU is selected
# ===========================================================================

def test_6_office_dgpu_includes_gpu_when_explicitly_needed():
    cpu = _cpu(socket="AM5", has_igpu=False, tdp_w=65, price=8000)
    gpu = _gpu(tier=GpuTier.MID, tdp_w=150, price=10000)
    mb = _mb()
    ram = _ram()
    psu = _psu(wattage=650, price=2500)
    case = _case()
    ssd = _ssd()
    cooler = _cooler()

    pool = _pool(
        _scored(cpu, 0.8), _scored(gpu, 0.8), _scored(mb, 0.7),
        _scored(ram, 0.75), _scored(psu, 0.7), _scored(case, 0.6),
        _scored(ssd, 0.7), _scored(cooler, 0.65),
    )
    req = _req(
        usage=Usage.OFFICE,
        discrete_gpu_needs=[DiscreteGpuNeed.VIDEO_EDITING],
        budget=50000,
    )

    b, rep = build(req, pool)

    assert b.gpu_mode is GpuMode.DISCRETE
    assert b.items[ComponentType.GPU] is gpu
    assert rep.has_critical_error is False


# ===========================================================================
# 7, 8, 9  Cooler decision (also tested via the cooler_decision function)
# ===========================================================================

def test_7_cooler_stock_included_for_low_tdp_cpu_with_stock():
    cpu = _cpu(stock_cooler_included=True, tdp_w=65)
    status, cooler = decide_cooler(cpu, CoolerPreference.AUTO, [_cooler()])
    assert status is CoolerStatus.STOCK_INCLUDED
    assert cooler is None


def test_7b_cooler_stock_included_propagates_through_build():
    cpu = _cpu(stock_cooler_included=True, tdp_w=65, price=6000)
    pool = _pool(
        _scored(cpu), _scored(_mb()), _scored(_ram()),
        _scored(_psu(wattage=550)), _scored(_case()), _scored(_ssd()),
    )
    req = _req(usage=Usage.OFFICE, budget=30000)
    cpu_igpu = _cpu(stock_cooler_included=True, tdp_w=65, has_igpu=True, price=6000, cid="cpu_igpu")
    pool = _pool(
        _scored(cpu_igpu), _scored(_mb()), _scored(_ram()),
        _scored(_psu(wattage=550)), _scored(_case()), _scored(_ssd()),
    )
    b, _ = build(req, pool)
    assert b.cooler_status is CoolerStatus.STOCK_INCLUDED


def test_8_cooler_independent_for_high_tdp_cpu():
    cpu = _cpu(stock_cooler_included=True, tdp_w=125)  # over the 65 W threshold
    cooler = _cooler()
    status, picked = decide_cooler(cpu, CoolerPreference.AUTO, [cooler])
    assert status is CoolerStatus.INDEPENDENT
    assert picked is cooler


def test_8b_cooler_independent_when_no_stock_cooler_included():
    cpu = _cpu(stock_cooler_included=False, tdp_w=65)
    cooler = _cooler()
    status, picked = decide_cooler(cpu, CoolerPreference.AUTO, [cooler])
    assert status is CoolerStatus.INDEPENDENT
    assert picked is cooler


def test_9_cooler_independent_required_but_no_candidates_fails():
    cpu = _cpu(stock_cooler_included=False, tdp_w=65)
    with pytest.raises(CoolerDecisionError):
        decide_cooler(cpu, CoolerPreference.AUTO, [])


def test_9b_build_surfaces_cooler_failure_clearly():
    cpu = _cpu(stock_cooler_included=False, tdp_w=125, price=8000)
    pool = _pool(
        _scored(cpu), _scored(_gpu(tdp_w=200)), _scored(_mb()), _scored(_ram()),
        _scored(_psu(wattage=750)), _scored(_case()), _scored(_ssd()),
        # No cooler candidates!
    )
    req = _req(usage=Usage.GAMING, budget=50000)
    with pytest.raises(BuilderError) as exc:
        build(req, pool)
    assert "cooler" in str(exc.value).lower() or "Cooler" in str(exc.value)


# ===========================================================================
# 10  PSU formula
# ===========================================================================

def test_10_psu_formula_matches_spec():
    # +100 dominates at low combined TDP.
    assert required_psu_wattage(65, 0) == max(165.0, 65 * 1.3) == 165.0
    # *1.3 dominates when combined TDP > 333 W.
    assert required_psu_wattage(170, 320) == max(170 + 320 + 100, (170 + 320) * 1.3)
    # iGPU build → gpu_tdp == 0.
    assert required_psu_wattage(65, 0) == 165.0


# ===========================================================================
# 11  total_price ≤ budget always
# ===========================================================================

def test_11_total_price_never_exceeds_budget():
    cpu = _cpu(price=6000)
    gpu = _gpu(price=18000)
    pool = _pool(
        _scored(cpu, 0.8), _scored(gpu, 0.85), _scored(_mb(price=4500), 0.7),
        _scored(_ram(price=2800), 0.75), _scored(_psu(wattage=750, price=3000), 0.7),
        _scored(_case(price=2500), 0.6), _scored(_ssd(price=2500), 0.7),
        _scored(_cooler(price=1500), 0.65),
    )
    req = _req(usage=Usage.GAMING, budget=50000)
    b, _ = build(req, pool)
    assert b.total_price_twd <= req.budget_twd


# ===========================================================================
# 12  Office low utilisation → marked, not failed
# ===========================================================================

def test_12_office_low_utilization_marked_not_failed():
    cpu_igpu = _cpu(socket="AM5", has_igpu=True, stock_cooler_included=True, tdp_w=65, price=6000)
    mb = _mb(price=3500)
    ram = _ram(price=2000)
    psu = _psu(wattage=550, price=1800)
    case = _case(price=1500)
    ssd = _ssd(price=1500)

    pool = _pool(
        _scored(cpu_igpu), _scored(mb), _scored(ram),
        _scored(psu), _scored(case), _scored(ssd),
    )
    # Budget is far above what the cheap office build needs.
    req = _req(usage=Usage.OFFICE, budget=60000)

    b, rep = build(req, pool)
    assert b.budget_warning is BudgetWarning.LOW_UTILIZATION
    assert b.total_price_twd < req.budget_twd * 0.85
    assert rep.has_critical_error is False


# ===========================================================================
# 13  Gaming over-budget → downgrade attempted
# ===========================================================================

def test_13_gaming_over_budget_downgrades_to_fit():
    # Two GPUs: expensive top-score, cheap second.
    gpu_expensive = _gpu(cid="gpu_expensive", price=30000)  # score 0.9
    gpu_cheap = _gpu(cid="gpu_cheap", price=10000)          # score 0.5
    cpu = _cpu(price=6000)
    mb = _mb(price=4500)
    ram = _ram(price=2800)
    psu = _psu(wattage=750, price=3000)
    case = _case(price=2500)
    ssd = _ssd(price=2500)
    cooler = _cooler(price=1500)

    pool = _pool(
        _scored(gpu_expensive, 0.90), _scored(gpu_cheap, 0.50),
        _scored(cpu, 0.8), _scored(mb, 0.7), _scored(ram, 0.75),
        _scored(psu, 0.7), _scored(case, 0.6), _scored(ssd, 0.7), _scored(cooler, 0.65),
    )
    # Sum with expensive GPU: 30000 + 6000 + 4500 + 2800 + 3000 + 2500 + 2500 + 1500 = 52800.
    # Sum with cheap GPU:     10000 + 6000 + 4500 + 2800 + 3000 + 2500 + 2500 + 1500 = 32800.
    req = _req(usage=Usage.GAMING, budget=40000)

    b, _ = build(req, pool)
    assert b.total_price_twd <= 40000
    assert b.items[ComponentType.GPU] is gpu_cheap  # downgraded


# ===========================================================================
# 14  Socket mismatch → swap MB or CPU, not invalid build
# ===========================================================================

def test_14_socket_mismatch_resolved_by_backtracking():
    # Top-score CPU is LGA1700; only MB available is AM5.
    cpu_lga = _cpu(cid="cpu_intel", socket="LGA1700", price=6500)
    cpu_amd = _cpu(cid="cpu_amd", socket="AM5", price=6000)
    mb_am5 = _mb(cid="mb_am5", socket="AM5")

    pool = _pool(
        _scored(cpu_lga, 0.90), _scored(cpu_amd, 0.70),
        _scored(_gpu(), 0.85), _scored(mb_am5, 0.85),
        _scored(_ram(), 0.75), _scored(_psu(wattage=750), 0.7),
        _scored(_case(), 0.6), _scored(_ssd(), 0.7), _scored(_cooler(), 0.65),
    )
    req = _req(usage=Usage.GAMING, budget=50000)

    b, rep = build(req, pool)
    # Greedy must fall back to AMD CPU because no LGA1700 MB exists.
    assert b.items[ComponentType.CPU] is cpu_amd
    assert b.items[ComponentType.MB] is mb_am5
    assert rep.has_critical_error is False


# ===========================================================================
# 15  Infeasible pool → clear BuilderError, no crash
# ===========================================================================

def test_15_missing_cpu_pool_raises_clear_error():
    # Pool has GPU/MB/etc but no CPU at all.
    pool = _pool(
        _scored(_gpu(), 0.8), _scored(_mb(), 0.7), _scored(_ram(), 0.7),
        _scored(_psu(), 0.7), _scored(_case(), 0.6), _scored(_ssd(), 0.7),
        _scored(_cooler(), 0.65),
    )
    req = _req(usage=Usage.GAMING, budget=50000)
    with pytest.raises(BuilderError) as exc:
        build(req, pool)
    assert "cpu" in str(exc.value).lower()


def test_15b_completely_empty_pool_raises_clear_error():
    pool: dict = {}
    req = _req(usage=Usage.OFFICE, budget=30000)
    with pytest.raises(BuilderError):
        build(req, pool)


def test_15c_office_igpu_with_no_igpu_cpus_in_pool_fails_clearly():
    # User wants office iGPU mode but no CPU in pool has iGPU.
    no_igpu_cpu = _cpu(has_igpu=False, stock_cooler_included=True, tdp_w=65, price=6000)
    pool = _pool(
        _scored(no_igpu_cpu), _scored(_mb()), _scored(_ram()),
        _scored(_psu(wattage=550)), _scored(_case()), _scored(_ssd()),
    )
    req = _req(usage=Usage.OFFICE, budget=30000)
    with pytest.raises(BuilderError):
        build(req, pool)


# ===========================================================================
# 16  Builder package has no forbidden imports
# ===========================================================================

def test_16_builder_package_has_no_forbidden_dependencies():
    forbidden = (
        "pc_agent.db",
        "pc_agent.llm",
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.background",
        "anthropic",
        "openai",
        "httpx",
        "requests",
        "sqlite3",
        "sqlalchemy",
        "hermes",
    )
    builder_dir = Path(builder_pkg.__file__).parent
    py_files = list(builder_dir.glob("*.py"))
    assert py_files, "expected builder/*.py files"
    offenders: list[str] = []
    for f in py_files:
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
