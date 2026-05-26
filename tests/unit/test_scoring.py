"""Unit tests for the scoring engine.

Verifies the 11 properties enumerated in the spec:

  1.  Every sub-score returns a float in [0, 1].
  2.  Missing price → value_score returns 0.5.
  3.  Missing ForumScore → forum_score returns 0.5.
  4.  controversy_score > 0.7 lowers forum_score (but never to zero).
  5.  Office + no discrete_gpu_needs: discrete GPU usage_match_score is low.
  6.  Office + CPU with iGPU: usage_match_score is high.
  7.  budget_fit_score peaks near target_budget.
  8.  preference_match_score reflects CPU / GPU brand preferences.
  9.  aggregate_score applies the documented weights.
  10. aggregate_score.total_score stays in [0, 1].
  11. The scoring package imports nothing from DB / LLM / compatibility.
"""

import math
from pathlib import Path

import pc_agent.scoring as scoring_pkg
from pc_agent.models import (
    CaseSizePref,
    CaseSpec,
    Component,
    ComponentType,
    CoolerSpec,
    CpuBrandPref,
    CpuSpec,
    DiscreteGpuNeed,
    FormFactor,
    ForumScore,
    GpuBrandPref,
    GpuSpec,
    GpuTier,
    Interface,
    MbSpec,
    PsuSpec,
    RamGen,
    RamSpec,
    SsdSpec,
    Usage,
    UserRequirement,
)
from pc_agent.scoring import (
    WEIGHTS,
    aggregate_score,
    budget_fit_score,
    forum_score,
    preference_match_score,
    usage_match_score,
    value_score,
)


# ---------------------------------------------------------------------------
# Component / requirement factories
# ---------------------------------------------------------------------------

def _cpu(
    *,
    brand="AMD",
    socket="AM5",
    tdp_w=65,
    cores=6,
    threads=12,
    has_igpu=False,
    price=6000,
    cid="cpu_x",
) -> Component:
    return Component(
        id=cid,
        type=ComponentType.CPU,
        brand=brand,
        model="m",
        spec=CpuSpec(
            socket=socket,
            tdp_w=tdp_w,
            cores=cores,
            threads=threads,
            has_igpu=has_igpu,
            stock_cooler_included=False,
        ),
        seed_price_twd=price,
    )


def _gpu(
    *,
    brand="NVIDIA",
    tier=GpuTier.HIGH,
    vram_gb=12,
    tdp_w=200,
    price=19000,
    cid="gpu_x",
) -> Component:
    return Component(
        id=cid,
        type=ComponentType.GPU,
        brand=brand,
        model="m",
        spec=GpuSpec(
            vram_gb=vram_gb,
            tdp_w=tdp_w,
            length_mm=270,
            power_connector="12VHPWR",
            tier=tier,
        ),
        seed_price_twd=price,
    )


def _mb(*, price=4500, cid="mb_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.MB,
        brand="b",
        model="m",
        spec=MbSpec(
            socket="AM5",
            form_factor=FormFactor.ATX,
            ram_gen=RamGen.DDR5,
            ram_slots=4,
            m2_slots=3,
            chipset="B650",
        ),
        seed_price_twd=price,
    )


def _ram(*, capacity_gb=32, price=3000, cid="ram_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.RAM,
        brand="b",
        model="m",
        spec=RamSpec(gen=RamGen.DDR5, capacity_gb=capacity_gb, speed_mhz=6000, modules=2),
        seed_price_twd=price,
    )


def _ssd(*, capacity_gb=1000, iface=Interface.NVME, price=2500, cid="ssd_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.SSD,
        brand="b",
        model="m",
        spec=SsdSpec(capacity_gb=capacity_gb, interface=iface, read_mb_s=7000),
        seed_price_twd=price,
    )


def _psu(*, wattage=750, price=3000, cid="psu_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.PSU,
        brand="b",
        model="m",
        spec=PsuSpec(wattage=wattage, efficiency="80+ Gold", modular_bool=True),
        seed_price_twd=price,
    )


def _case(*, form_factor_support=None, price=2500, cid="case_x") -> Component:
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


def _cooler(*, noise_db=27.5, tdp_rating_w=180, price=1500, cid="cooler_x") -> Component:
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


def _req(
    *,
    usage=Usage.GAMING,
    budget=40000,
    discrete_gpu_needs=None,
    cpu_brand_pref=CpuBrandPref.NONE,
    gpu_brand_pref=GpuBrandPref.NONE,
    prefer_quiet=False,
    prefer_low_power=False,
    case_size_pref=CaseSizePref.NONE,
) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget,
        usage=usage,
        discrete_gpu_needs=discrete_gpu_needs or [],
        cpu_brand_pref=cpu_brand_pref,
        gpu_brand_pref=gpu_brand_pref,
        prefer_quiet=prefer_quiet,
        prefer_low_power=prefer_low_power,
        case_size_pref=case_size_pref,
        raw_input="x",
    )


# ---------------------------------------------------------------------------
# 1. All sub-scores stay within [0, 1] across a broad sweep.
# ---------------------------------------------------------------------------

def test_all_subscores_stay_in_unit_interval():
    components = [
        _cpu(has_igpu=True, price=4000),
        _cpu(has_igpu=False, price=12000, cores=16, threads=32, tdp_w=170),
        _gpu(tier=GpuTier.ENTRY, vram_gb=6, tdp_w=130, price=8000),
        _gpu(tier=GpuTier.FLAGSHIP, vram_gb=24, tdp_w=450, price=60000),
        _mb(),
        _ram(capacity_gb=16, price=1500),
        _ssd(iface=Interface.SATA, capacity_gb=500, price=1500),
        _psu(wattage=550, price=1800),
        _case(),
        _cooler(noise_db=42.0),
    ]
    requirements = [
        _req(usage=Usage.GAMING),
        _req(usage=Usage.OFFICE),
        _req(
            usage=Usage.OFFICE,
            discrete_gpu_needs=[DiscreteGpuNeed.VIDEO_EDITING],
        ),
    ]
    fs_samples = [
        None,
        ForumScore(
            component_id="x",
            positive_score=0.6, negative_score=0.1,
            controversy_score=0.15, evidence_count=8,
            recency_score=0.8, final_forum_score=0.55,
        ),
        ForumScore(
            component_id="x",
            positive_score=0.5, negative_score=0.5,
            controversy_score=1.0, evidence_count=10,
            recency_score=0.5, final_forum_score=0.1,
        ),
    ]
    targets = [None, 0, 1000, 18000, 60000]

    for c in components:
        for r in requirements:
            for fs in fs_samples:
                for t in targets:
                    v = value_score(c, c.seed_price_twd)
                    u = usage_match_score(c, r)
                    f = forum_score(fs)
                    b = budget_fit_score(c.seed_price_twd, t)
                    p = preference_match_score(c, r)
                    for name, s in [
                        ("value", v), ("usage", u), ("forum", f),
                        ("budget", b), ("pref", p),
                    ]:
                        assert 0.0 <= s <= 1.0, (
                            f"{name}_score out of range: {s} for {c.id}"
                        )


# ---------------------------------------------------------------------------
# 2. Missing price → value_score = 0.5
# ---------------------------------------------------------------------------

def test_value_score_returns_neutral_when_price_missing():
    cpu_no_price = _cpu(price=None)  # type: ignore[arg-type]
    assert value_score(cpu_no_price, None) == 0.5
    assert value_score(cpu_no_price, 0) == 0.5
    assert value_score(cpu_no_price, -1) == 0.5


def test_value_score_responds_to_price():
    cpu = _cpu()
    cheap = value_score(cpu, 3000)
    pricey = value_score(cpu, 12000)
    assert cheap > pricey  # better VFM at lower price
    assert 0.0 < pricey < cheap < 1.0


# ---------------------------------------------------------------------------
# 3. Missing ForumScore → forum_score = 0.5
# ---------------------------------------------------------------------------

def test_forum_score_returns_neutral_when_no_evidence():
    assert forum_score(None) == 0.5
    empty = ForumScore(
        component_id="x",
        positive_score=0.0, negative_score=0.0,
        controversy_score=0.0, evidence_count=0,
        recency_score=0.0, final_forum_score=0.0,
    )
    assert forum_score(empty) == 0.5


# ---------------------------------------------------------------------------
# 4. High controversy lowers forum_score (but not to zero).
# ---------------------------------------------------------------------------

def test_forum_score_penalises_high_controversy():
    base = ForumScore(
        component_id="x",
        positive_score=0.6, negative_score=0.2,
        controversy_score=0.2, evidence_count=10,
        recency_score=0.8, final_forum_score=0.8,
    )
    controversial = base.model_copy(update={"controversy_score": 0.95})

    base_score = forum_score(base)
    controv_score = forum_score(controversial)
    assert controv_score < base_score
    assert controv_score > 0  # never zero
    # at controversy=0.95, multiplier = 1 - 0.5*((0.95-0.7)/0.3) ≈ 0.583
    assert math.isclose(controv_score, 0.8 * (1 - 0.5 * (0.25 / 0.3)), rel_tol=1e-6)


def test_forum_score_no_penalty_at_or_below_threshold():
    fs_at_threshold = ForumScore(
        component_id="x",
        positive_score=0.5, negative_score=0.3,
        controversy_score=0.70, evidence_count=10,
        recency_score=0.7, final_forum_score=0.6,
    )
    assert forum_score(fs_at_threshold) == 0.6


# ---------------------------------------------------------------------------
# 5. Office without discrete_gpu_needs → low usage_match for discrete GPU.
# ---------------------------------------------------------------------------

def test_office_no_dgpu_need_penalises_discrete_gpu():
    req = _req(usage=Usage.OFFICE)
    gpu = _gpu(tier=GpuTier.HIGH)
    score = usage_match_score(gpu, req)
    assert score < 0.3, score


def test_office_with_dgpu_need_accepts_discrete_gpu():
    req = _req(
        usage=Usage.OFFICE,
        discrete_gpu_needs=[DiscreteGpuNeed.VIDEO_EDITING],
    )
    gpu = _gpu(tier=GpuTier.MID)
    score = usage_match_score(gpu, req)
    assert score >= 0.7


# ---------------------------------------------------------------------------
# 6. Office + CPU has_igpu → higher usage_match than no-iGPU CPU.
# ---------------------------------------------------------------------------

def test_office_cpu_with_igpu_scores_higher_than_without():
    req = _req(usage=Usage.OFFICE)
    cpu_igpu = _cpu(has_igpu=True)
    cpu_no_igpu = _cpu(has_igpu=False)
    s_with = usage_match_score(cpu_igpu, req)
    s_without = usage_match_score(cpu_no_igpu, req)
    assert s_with > s_without
    assert s_with >= 0.9


# ---------------------------------------------------------------------------
# 7. budget_fit_score peaks near the category target.
# ---------------------------------------------------------------------------

def test_budget_fit_peaks_near_target():
    target = 10000
    on_target = budget_fit_score(target, target)
    under = budget_fit_score(5000, target)
    way_over = budget_fit_score(20000, target)
    assert on_target == 1.0
    assert under < on_target
    assert way_over < on_target
    # Overspending should drop faster than underspending.
    assert way_over < under


def test_budget_fit_neutral_when_inputs_missing():
    assert budget_fit_score(None, 10000) == 0.5
    assert budget_fit_score(5000, None) == 0.5
    assert budget_fit_score(5000, 0) == 0.5


# ---------------------------------------------------------------------------
# 8. preference_match reflects CPU / GPU brand preference.
# ---------------------------------------------------------------------------

def test_preference_match_cpu_brand_preference():
    intel_cpu = _cpu(brand="Intel")
    amd_cpu = _cpu(brand="AMD")

    req_want_intel = _req(cpu_brand_pref=CpuBrandPref.INTEL)
    req_want_amd = _req(cpu_brand_pref=CpuBrandPref.AMD)
    req_neutral = _req()

    assert preference_match_score(intel_cpu, req_want_intel) > preference_match_score(amd_cpu, req_want_intel)
    assert preference_match_score(amd_cpu, req_want_amd) > preference_match_score(intel_cpu, req_want_amd)
    # neutral pref → 0.5 baseline
    assert preference_match_score(amd_cpu, req_neutral) == 0.5


def test_preference_match_gpu_brand_preference():
    nv_gpu = _gpu(brand="NVIDIA")
    amd_gpu = _gpu(brand="AMD")
    req_want_nv = _req(gpu_brand_pref=GpuBrandPref.NVIDIA)
    assert preference_match_score(nv_gpu, req_want_nv) > preference_match_score(amd_gpu, req_want_nv)


def test_preference_match_neutral_for_unscored_types():
    # MB, RAM, SSD, PSU have no preference axis in MVP → 0.5.
    req = _req(cpu_brand_pref=CpuBrandPref.INTEL, prefer_quiet=True)
    for c in [_mb(), _ram(), _ssd(), _psu()]:
        assert preference_match_score(c, req) == 0.5


# ---------------------------------------------------------------------------
# Purity: scoring must not mutate inputs (especially CPU/GPU TDP under
# prefer_low_power, which reads tdp_w into a local but must not write).
# ---------------------------------------------------------------------------

def test_preference_match_does_not_mutate_cpu():
    cpu = _cpu(brand="AMD", tdp_w=170)
    snapshot = cpu.model_dump()
    req = _req(prefer_low_power=True, cpu_brand_pref=CpuBrandPref.AMD)
    _ = preference_match_score(cpu, req)
    assert cpu.model_dump() == snapshot
    assert cpu.spec.tdp_w == 170


def test_preference_match_does_not_mutate_gpu():
    gpu = _gpu(brand="NVIDIA", tdp_w=320)
    snapshot = gpu.model_dump()
    req = _req(prefer_low_power=True, gpu_brand_pref=GpuBrandPref.NVIDIA)
    _ = preference_match_score(gpu, req)
    assert gpu.model_dump() == snapshot
    assert gpu.spec.tdp_w == 320


def test_aggregate_score_does_not_mutate_inputs():
    cpu = _cpu(brand="Intel", tdp_w=125)
    req = _req(prefer_low_power=True, cpu_brand_pref=CpuBrandPref.INTEL)
    fs = ForumScore(
        component_id=cpu.id,
        positive_score=0.6, negative_score=0.2,
        controversy_score=0.2, evidence_count=8,
        recency_score=0.7, final_forum_score=0.6,
    )
    cpu_snap = cpu.model_dump()
    req_snap = req.model_dump()
    fs_snap = fs.model_dump()

    _ = aggregate_score(
        component=cpu,
        requirement=req,
        forum_score_obj=fs,
        target_budget_twd=7000,
    )

    assert cpu.model_dump() == cpu_snap
    assert req.model_dump() == req_snap
    assert fs.model_dump() == fs_snap


# ---------------------------------------------------------------------------
# 9. aggregate_score uses the documented weights.
# ---------------------------------------------------------------------------

def test_aggregate_score_uses_documented_weights():
    assert WEIGHTS["value"] == 0.35
    assert WEIGHTS["usage_match"] == 0.25
    assert WEIGHTS["forum"] == 0.20
    assert WEIGHTS["budget_fit"] == 0.15
    assert WEIGHTS["preference_match"] == 0.05
    assert math.isclose(sum(WEIGHTS.values()), 1.0)

    cpu = _cpu(brand="AMD", price=6000)
    req = _req(usage=Usage.GAMING, cpu_brand_pref=CpuBrandPref.AMD)
    fs = ForumScore(
        component_id=cpu.id,
        positive_score=0.7, negative_score=0.1,
        controversy_score=0.15, evidence_count=10,
        recency_score=0.8, final_forum_score=0.65,
    )

    scored = aggregate_score(
        component=cpu,
        requirement=req,
        forum_score_obj=fs,
        target_budget_twd=7000,
    )

    expected = (
        0.35 * value_score(cpu, 6000)
        + 0.25 * usage_match_score(cpu, req)
        + 0.20 * forum_score(fs)
        + 0.15 * budget_fit_score(6000, 7000)
        + 0.05 * preference_match_score(cpu, req)
    )
    assert math.isclose(scored.total_score, expected, rel_tol=1e-9)
    # Sub-scores in the report match the individual functions exactly.
    assert math.isclose(scored.value_score, value_score(cpu, 6000))
    assert math.isclose(scored.usage_match_score, usage_match_score(cpu, req))
    assert math.isclose(scored.forum_score, forum_score(fs))
    assert math.isclose(scored.budget_fit_score, budget_fit_score(6000, 7000))
    assert math.isclose(scored.preference_match_score, preference_match_score(cpu, req))


# ---------------------------------------------------------------------------
# 10. aggregate_score.total_score stays in [0, 1] across many builds.
# ---------------------------------------------------------------------------

def test_aggregate_score_total_stays_in_unit_interval():
    components = [
        _cpu(price=4000), _cpu(price=20000, cores=16, threads=32),
        _gpu(tier=GpuTier.ENTRY, price=7000), _gpu(tier=GpuTier.FLAGSHIP, price=80000),
        _mb(), _ram(price=900), _ssd(), _psu(), _case(), _cooler(),
    ]
    req = _req(usage=Usage.OFFICE, prefer_quiet=True, case_size_pref=CaseSizePref.MATX)
    for c in components:
        scored_a = aggregate_score(
            component=c, requirement=req,
            forum_score_obj=None, target_budget_twd=None,
        )
        scored_b = aggregate_score(
            component=c, requirement=req,
            forum_score_obj=ForumScore(
                component_id=c.id,
                positive_score=0.9, negative_score=0.05,
                controversy_score=0.05, evidence_count=20,
                recency_score=1.0, final_forum_score=1.0,
            ),
            target_budget_twd=(c.seed_price_twd or 5000),
        )
        for s in (scored_a, scored_b):
            assert 0.0 <= s.total_score <= 1.0, s


# ---------------------------------------------------------------------------
# 11. Scoring package must not import DB, LLM, or compatibility code.
# ---------------------------------------------------------------------------

def test_scoring_package_has_no_forbidden_dependencies():
    forbidden_substrings = (
        "pc_agent.db",
        "pc_agent.llm",
        "pc_agent.compatibility",
        "anthropic",
        "openai",
        "httpx",
        "requests",
        "sqlite3",
        "sqlalchemy",
    )
    scoring_dir = Path(scoring_pkg.__file__).parent
    py_files = list(scoring_dir.glob("*.py"))
    assert py_files, "expected scoring/*.py files to exist"
    offenders: list[str] = []
    for f in py_files:
        text = f.read_text(encoding="utf-8")
        for needle in forbidden_substrings:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden module {needle!r}")
    assert not offenders, offenders
