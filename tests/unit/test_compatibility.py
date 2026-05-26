"""Unit tests for the compatibility engine."""

from pc_agent.compatibility import check_build
from pc_agent.models import (
    Build,
    BudgetWarning,
    CaseSpec,
    Component,
    ComponentType,
    CoolerStatus,
    CpuSpec,
    FormFactor,
    GpuMode,
    GpuSpec,
    GpuTier,
    MbSpec,
    PsuSpec,
    RamGen,
    RamSpec,
    RuleSeverity,
    RuleStatus,
)


# ---------------------------------------------------------------------------
# Component factories — sensible defaults, override what each test needs.
# ---------------------------------------------------------------------------

def _cpu(*, socket="AM5", tdp_w=65, has_igpu=False, cid="cpu_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.CPU,
        brand="b",
        model="m",
        spec=CpuSpec(
            socket=socket,
            tdp_w=tdp_w,
            cores=6,
            threads=12,
            has_igpu=has_igpu,
            stock_cooler_included=False,
        ),
    )


def _mb(
    *,
    socket="AM5",
    form_factor=FormFactor.ATX,
    ram_gen=RamGen.DDR5,
    ram_slots=4,
    cid="mb_x",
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
    )


def _ram(*, gen=RamGen.DDR5, modules=2, cid="ram_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.RAM,
        brand="b",
        model="m",
        spec=RamSpec(gen=gen, capacity_gb=32, speed_mhz=6000, modules=modules),
    )


def _psu(*, wattage=750, cid="psu_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.PSU,
        brand="b",
        model="m",
        spec=PsuSpec(wattage=wattage, efficiency="80+ Gold", modular_bool=True),
    )


def _case(*, form_factor_support=None, cid="case_x") -> Component:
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
    )


def _gpu(*, tdp_w=200, cid="gpu_x") -> Component:
    return Component(
        id=cid,
        type=ComponentType.GPU,
        brand="b",
        model="m",
        spec=GpuSpec(
            vram_gb=12,
            tdp_w=tdp_w,
            length_mm=270,
            power_connector="12VHPWR",
            tier=GpuTier.HIGH,
        ),
    )


def _gaming_build(
    *,
    cpu=None,
    mb=None,
    ram=None,
    psu=None,
    case=None,
    gpu=None,
) -> Build:
    return Build(
        items={
            ComponentType.CPU: cpu if cpu is not None else _cpu(),
            ComponentType.MB: mb if mb is not None else _mb(),
            ComponentType.RAM: ram if ram is not None else _ram(),
            ComponentType.PSU: psu if psu is not None else _psu(),
            ComponentType.CASE: case if case is not None else _case(),
            ComponentType.GPU: gpu if gpu is not None else _gpu(),
        },
        gpu_mode=GpuMode.DISCRETE,
        cooler_status=CoolerStatus.INDEPENDENT,
        total_price_twd=40000,
        budget_utilization=0.95,
    )


def _office_igpu_build(*, cpu=None) -> Build:
    return Build(
        items={
            ComponentType.CPU: cpu if cpu is not None else _cpu(has_igpu=True),
            ComponentType.MB: _mb(),
            ComponentType.RAM: _ram(),
            ComponentType.PSU: _psu(wattage=550),
            ComponentType.CASE: _case(),
            ComponentType.GPU: None,
        },
        gpu_mode=GpuMode.INTEGRATED,
        cooler_status=CoolerStatus.STOCK_INCLUDED,
        total_price_twd=20000,
        budget_utilization=0.83,
        budget_warning=BudgetWarning.LOW_UTILIZATION,
    )


def _checks_by_id(report):
    return {c.rule_id: c for c in report.checks}


# ---------------------------------------------------------------------------
# 1. Fully compatible gaming build
# ---------------------------------------------------------------------------

def test_case_1_fully_compatible_gaming_build():
    build = _gaming_build()
    report = check_build(build)
    by_id = _checks_by_id(report)

    for rid in ("R1", "R2", "R3", "R4", "R5", "R6", "R7"):
        assert by_id[rid].status is RuleStatus.PASS, by_id[rid].message
        assert by_id[rid].severity is RuleSeverity.CRITICAL

    for wid in ("W1", "W2", "W3", "W4", "W5"):
        assert by_id[wid].status is RuleStatus.NOT_VERIFIED
        assert by_id[wid].severity is RuleSeverity.WARNING

    assert report.has_critical_error is False
    assert report.has_warning is True
    assert report.not_verified_count == 5


# ---------------------------------------------------------------------------
# 2. R1 fail — CPU socket vs MB socket mismatch
# ---------------------------------------------------------------------------

def test_case_2_r1_socket_mismatch():
    build = _gaming_build(
        cpu=_cpu(socket="LGA1700"),
        mb=_mb(socket="AM5"),
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R1"].status is RuleStatus.FAIL
    assert by_id["R1"].severity is RuleSeverity.CRITICAL
    assert "LGA1700" in by_id["R1"].message and "AM5" in by_id["R1"].message
    assert report.has_critical_error is True


# ---------------------------------------------------------------------------
# 3. R2 fail — RAM generation mismatch
# ---------------------------------------------------------------------------

def test_case_3_r2_ram_generation_mismatch():
    build = _gaming_build(
        ram=_ram(gen=RamGen.DDR4),
        mb=_mb(ram_gen=RamGen.DDR5),
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R2"].status is RuleStatus.FAIL
    assert by_id["R2"].severity is RuleSeverity.CRITICAL
    assert report.has_critical_error is True


# ---------------------------------------------------------------------------
# 4. R3 fail — RAM modules exceed MB slots
# ---------------------------------------------------------------------------

def test_case_4_r3_ram_modules_exceed_slots():
    build = _gaming_build(
        ram=_ram(modules=4),
        mb=_mb(ram_slots=2),
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R3"].status is RuleStatus.FAIL
    assert by_id["R3"].severity is RuleSeverity.CRITICAL
    assert report.has_critical_error is True


# ---------------------------------------------------------------------------
# 5. R4 fail — PSU wattage insufficient
# ---------------------------------------------------------------------------

def test_case_5_r4_psu_under_required():
    # CPU 65W + GPU 200W = 265W; required = max(365, 344.5) = 365W. 300W fails.
    build = _gaming_build(psu=_psu(wattage=300), gpu=_gpu(tdp_w=200))
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R4"].status is RuleStatus.FAIL
    assert by_id["R4"].severity is RuleSeverity.CRITICAL
    assert "300W" in by_id["R4"].message
    assert report.has_critical_error is True


def test_case_5b_r4_pass_when_psu_meets_required():
    # Same TDPs, 450W PSU >= 365W required.
    build = _gaming_build(psu=_psu(wattage=450), gpu=_gpu(tdp_w=200))
    report = check_build(build)
    assert _checks_by_id(report)["R4"].status is RuleStatus.PASS


def test_case_5c_r4_uses_zero_gpu_tdp_in_igpu_mode():
    # iGPU build: CPU 65W only. required = max(165, 84.5) = 165W. PSU 400W passes.
    build = _office_igpu_build()  # PSU=550W in helper
    report = check_build(build)
    by_id = _checks_by_id(report)
    assert by_id["R4"].status is RuleStatus.PASS
    # iGPU label should appear in message instead of GPU tdp.
    assert "no discrete GPU" in by_id["R4"].message


# ---------------------------------------------------------------------------
# 6. R5 fail — MB form factor not supported by case
# ---------------------------------------------------------------------------

def test_case_6_r5_mb_form_factor_not_supported():
    build = _gaming_build(
        mb=_mb(form_factor=FormFactor.ATX),
        case=_case(form_factor_support=[FormFactor.ITX]),
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R5"].status is RuleStatus.FAIL
    assert by_id["R5"].severity is RuleSeverity.CRITICAL
    assert report.has_critical_error is True


# ---------------------------------------------------------------------------
# 7. R6 pass — integrated mode with iGPU-capable CPU
# ---------------------------------------------------------------------------

def test_case_7_r6_pass_igpu_mode_with_igpu_cpu():
    build = _office_igpu_build(cpu=_cpu(has_igpu=True))
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R6"].status is RuleStatus.PASS
    assert by_id["R6"].severity is RuleSeverity.CRITICAL
    assert report.has_critical_error is False


# ---------------------------------------------------------------------------
# 8. R6 fail — integrated mode without iGPU on CPU
# ---------------------------------------------------------------------------

def test_case_8_r6_fail_igpu_mode_without_igpu_cpu():
    build = _office_igpu_build(cpu=_cpu(has_igpu=False))
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R6"].status is RuleStatus.FAIL
    assert by_id["R6"].severity is RuleSeverity.CRITICAL
    assert "iGPU" in by_id["R6"].message or "igpu" in by_id["R6"].message.lower()
    assert report.has_critical_error is True


def test_case_8b_r6_not_applicable_for_discrete_mode():
    # Discrete mode with iGPU-less CPU is fine — R6 should NOT fire.
    build = _gaming_build(cpu=_cpu(has_igpu=False))
    report = check_build(build)
    assert _checks_by_id(report)["R6"].status is RuleStatus.PASS


# ---------------------------------------------------------------------------
# 9. Missing required components — fails gracefully, no crash
# ---------------------------------------------------------------------------

def test_case_9a_missing_cpu_does_not_crash():
    build = Build(
        items={
            ComponentType.CPU: None,
            ComponentType.MB: _mb(),
            ComponentType.RAM: _ram(),
            ComponentType.PSU: _psu(),
            ComponentType.CASE: _case(),
            ComponentType.GPU: _gpu(),
        },
        gpu_mode=GpuMode.DISCRETE,
        cooler_status=CoolerStatus.INDEPENDENT,
        total_price_twd=30000,
        budget_utilization=0.8,
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    # Rules that need CPU should fail critically.
    for rid in ("R1", "R4"):
        assert by_id[rid].status is RuleStatus.FAIL
        assert by_id[rid].severity is RuleSeverity.CRITICAL
        assert "CPU" in by_id[rid].message
    assert report.has_critical_error is True


def test_case_9b_empty_build_does_not_crash():
    build = Build(
        items={},
        gpu_mode=GpuMode.NONE,
        cooler_status=CoolerStatus.NOT_REQUIRED,
        total_price_twd=0,
        budget_utilization=0.0,
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    # Every critical rule needing components should fail; R6 (NONE mode) is N/A → PASS.
    for rid in ("R1", "R2", "R3", "R4", "R5"):
        assert by_id[rid].status is RuleStatus.FAIL
        assert by_id[rid].severity is RuleSeverity.CRITICAL
    assert by_id["R6"].status is RuleStatus.PASS
    assert report.has_critical_error is True
    # Warning rules still run.
    assert report.not_verified_count == 5


# ---------------------------------------------------------------------------
# 10. has_critical_error and not_verified_count are computed correctly
# ---------------------------------------------------------------------------

def test_case_10_report_aggregates_correctly_on_clean_build():
    report = check_build(_gaming_build())
    assert report.has_critical_error is False
    assert report.has_warning is True
    assert report.not_verified_count == 5
    # Exactly 12 checks: 7 critical (R1~R7) + 5 warning (W1~W5).
    assert len(report.checks) == 12


def test_case_10b_report_flags_critical_when_any_critical_fails():
    # Two simultaneous criticals failing.
    build = _gaming_build(
        cpu=_cpu(socket="LGA1700"),  # R1 fail
        mb=_mb(socket="AM5", ram_gen=RamGen.DDR5),
        ram=_ram(gen=RamGen.DDR4),   # R2 fail
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R1"].status is RuleStatus.FAIL
    assert by_id["R2"].status is RuleStatus.FAIL
    # R3~R6 still pass on their own data.
    assert by_id["R5"].status is RuleStatus.PASS
    assert report.has_critical_error is True
    assert report.not_verified_count == 5


# ---------------------------------------------------------------------------
# R7: discrete GPU presence
# ---------------------------------------------------------------------------

def test_case_r7_fail_discrete_mode_without_gpu():
    build = Build(
        items={
            ComponentType.CPU: _cpu(),
            ComponentType.MB: _mb(),
            ComponentType.RAM: _ram(),
            ComponentType.PSU: _psu(),
            ComponentType.CASE: _case(),
            ComponentType.GPU: None,
        },
        gpu_mode=GpuMode.DISCRETE,
        cooler_status=CoolerStatus.INDEPENDENT,
        total_price_twd=20000,
        budget_utilization=0.8,
    )
    report = check_build(build)
    by_id = _checks_by_id(report)

    assert by_id["R7"].status is RuleStatus.FAIL
    assert by_id["R7"].severity is RuleSeverity.CRITICAL
    assert "discrete" in by_id["R7"].message.lower()
    assert report.has_critical_error is True


def test_case_r7_pass_discrete_mode_with_gpu():
    build = _gaming_build()  # has GPU
    report = check_build(build)
    assert _checks_by_id(report)["R7"].status is RuleStatus.PASS


def test_case_r7_not_applicable_integrated_mode_without_gpu():
    # iGPU mode without GPU component is fine (R6 enforces iGPU correctness).
    build = _office_igpu_build(cpu=_cpu(has_igpu=True))
    report = check_build(build)
    assert _checks_by_id(report)["R7"].status is RuleStatus.PASS


def test_case_r7_not_applicable_none_mode_without_gpu():
    build = Build(
        items={},
        gpu_mode=GpuMode.NONE,
        cooler_status=CoolerStatus.NOT_REQUIRED,
        total_price_twd=0,
        budget_utilization=0.0,
    )
    report = check_build(build)
    assert _checks_by_id(report)["R7"].status is RuleStatus.PASS
