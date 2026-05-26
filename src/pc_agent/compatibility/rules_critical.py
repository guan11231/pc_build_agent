"""Critical compatibility rules R1~R6.

Each rule is a pure function `Build -> CompatibilityCheck`. Missing required
components yield a critical fail with an explanatory message — never a crash.
Wrong-typed specs (e.g. CPU slot holding a GpuSpec) are treated as developer
errors and raise AssertionError, since the Component model_validator guarantees
type↔spec.kind consistency.
"""

from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityCheck
from pc_agent.models.component import (
    CaseSpec,
    CpuSpec,
    GpuSpec,
    MbSpec,
    PsuSpec,
    RamSpec,
)
from pc_agent.models.enums import (
    ComponentType,
    GpuMode,
    RuleSeverity,
    RuleStatus,
)

_CRITICAL = RuleSeverity.CRITICAL


def _missing(rule_id: str, rule_name: str, missing_names: list[str]) -> CompatibilityCheck:
    return CompatibilityCheck(
        rule_id=rule_id,
        rule_name=rule_name,
        status=RuleStatus.FAIL,
        severity=_CRITICAL,
        message=(
            f"Missing required components for {rule_name}: {', '.join(missing_names)}."
        ),
        related_components=[],
    )


def _passed(
    rule_id: str, rule_name: str, message: str, related: list[str]
) -> CompatibilityCheck:
    return CompatibilityCheck(
        rule_id=rule_id,
        rule_name=rule_name,
        status=RuleStatus.PASS,
        severity=_CRITICAL,
        message=message,
        related_components=related,
    )


def _failed(
    rule_id: str, rule_name: str, message: str, related: list[str]
) -> CompatibilityCheck:
    return CompatibilityCheck(
        rule_id=rule_id,
        rule_name=rule_name,
        status=RuleStatus.FAIL,
        severity=_CRITICAL,
        message=message,
        related_components=related,
    )


def check_r1_cpu_mb_socket(build: Build) -> CompatibilityCheck:
    rule_id, rule_name = "R1", "cpu_mb_socket"
    cpu = build.items.get(ComponentType.CPU)
    mb = build.items.get(ComponentType.MB)
    missing = [name for name, val in (("CPU", cpu), ("MB", mb)) if val is None]
    if missing:
        return _missing(rule_id, rule_name, missing)
    assert isinstance(cpu.spec, CpuSpec)
    assert isinstance(mb.spec, MbSpec)
    if cpu.spec.socket == mb.spec.socket:
        return _passed(
            rule_id,
            rule_name,
            f"CPU socket {cpu.spec.socket} matches MB socket {mb.spec.socket}.",
            [cpu.id, mb.id],
        )
    return _failed(
        rule_id,
        rule_name,
        f"CPU socket {cpu.spec.socket} does not match MB socket {mb.spec.socket}.",
        [cpu.id, mb.id],
    )


def check_r2_ram_generation(build: Build) -> CompatibilityCheck:
    rule_id, rule_name = "R2", "ram_generation"
    ram = build.items.get(ComponentType.RAM)
    mb = build.items.get(ComponentType.MB)
    missing = [name for name, val in (("RAM", ram), ("MB", mb)) if val is None]
    if missing:
        return _missing(rule_id, rule_name, missing)
    assert isinstance(ram.spec, RamSpec)
    assert isinstance(mb.spec, MbSpec)
    if ram.spec.gen == mb.spec.ram_gen:
        return _passed(
            rule_id,
            rule_name,
            f"RAM {ram.spec.gen.value.upper()} matches MB {mb.spec.ram_gen.value.upper()}.",
            [ram.id, mb.id],
        )
    return _failed(
        rule_id,
        rule_name,
        f"RAM {ram.spec.gen.value.upper()} does not match MB {mb.spec.ram_gen.value.upper()}.",
        [ram.id, mb.id],
    )


def check_r3_ram_slot_count(build: Build) -> CompatibilityCheck:
    rule_id, rule_name = "R3", "ram_slot_count"
    ram = build.items.get(ComponentType.RAM)
    mb = build.items.get(ComponentType.MB)
    missing = [name for name, val in (("RAM", ram), ("MB", mb)) if val is None]
    if missing:
        return _missing(rule_id, rule_name, missing)
    assert isinstance(ram.spec, RamSpec)
    assert isinstance(mb.spec, MbSpec)
    if ram.spec.modules <= mb.spec.ram_slots:
        return _passed(
            rule_id,
            rule_name,
            f"RAM modules {ram.spec.modules} fit MB ram_slots {mb.spec.ram_slots}.",
            [ram.id, mb.id],
        )
    return _failed(
        rule_id,
        rule_name,
        f"RAM modules {ram.spec.modules} exceed MB ram_slots {mb.spec.ram_slots}.",
        [ram.id, mb.id],
    )


def check_r4_psu_wattage(build: Build) -> CompatibilityCheck:
    """required = max(cpu_tdp + gpu_tdp + 100, (cpu_tdp + gpu_tdp) * 1.3)

    gpu_tdp = 0 when gpu_mode is INTEGRATED/NONE or when no GPU component
    is present in the build.
    """
    rule_id, rule_name = "R4", "psu_wattage"
    cpu = build.items.get(ComponentType.CPU)
    psu = build.items.get(ComponentType.PSU)
    missing = [name for name, val in (("CPU", cpu), ("PSU", psu)) if val is None]
    if missing:
        return _missing(rule_id, rule_name, missing)
    assert isinstance(cpu.spec, CpuSpec)
    assert isinstance(psu.spec, PsuSpec)

    gpu = build.items.get(ComponentType.GPU)
    if build.gpu_mode in (GpuMode.INTEGRATED, GpuMode.NONE) or gpu is None:
        gpu_tdp = 0
        gpu_related: list[str] = []
        gpu_label = "no discrete GPU"
    else:
        assert isinstance(gpu.spec, GpuSpec)
        gpu_tdp = gpu.spec.tdp_w
        gpu_related = [gpu.id]
        gpu_label = f"GPU {gpu_tdp}W"

    cpu_tdp = cpu.spec.tdp_w
    total_tdp = cpu_tdp + gpu_tdp
    required = max(total_tdp + 100, total_tdp * 1.3)
    related = [cpu.id, psu.id] + gpu_related

    if psu.spec.wattage >= required:
        return _passed(
            rule_id,
            rule_name,
            f"PSU {psu.spec.wattage}W >= required {required:.0f}W "
            f"(CPU {cpu_tdp}W + {gpu_label}).",
            related,
        )
    return _failed(
        rule_id,
        rule_name,
        f"PSU {psu.spec.wattage}W < required {required:.0f}W "
        f"(CPU {cpu_tdp}W + {gpu_label}).",
        related,
    )


def check_r5_mb_case_form_factor(build: Build) -> CompatibilityCheck:
    rule_id, rule_name = "R5", "mb_case_form_factor"
    mb = build.items.get(ComponentType.MB)
    case = build.items.get(ComponentType.CASE)
    missing = [name for name, val in (("MB", mb), ("CASE", case)) if val is None]
    if missing:
        return _missing(rule_id, rule_name, missing)
    assert isinstance(mb.spec, MbSpec)
    assert isinstance(case.spec, CaseSpec)
    if mb.spec.form_factor in case.spec.form_factor_support:
        return _passed(
            rule_id,
            rule_name,
            f"MB form factor {mb.spec.form_factor.value.upper()} supported by case.",
            [mb.id, case.id],
        )
    supported = [f.value.upper() for f in case.spec.form_factor_support]
    return _failed(
        rule_id,
        rule_name,
        f"MB form factor {mb.spec.form_factor.value.upper()} not in case support {supported}.",
        [mb.id, case.id],
    )


def check_r6_integrated_gpu_requirement(build: Build) -> CompatibilityCheck:
    """Only enforces when gpu_mode == INTEGRATED. Otherwise passes vacuously."""
    rule_id, rule_name = "R6", "integrated_gpu_requirement"
    if build.gpu_mode != GpuMode.INTEGRATED:
        return _passed(
            rule_id,
            rule_name,
            f"gpu_mode={build.gpu_mode.value}; iGPU requirement not applicable.",
            [],
        )
    cpu = build.items.get(ComponentType.CPU)
    if cpu is None:
        return _missing(rule_id, rule_name, ["CPU"])
    assert isinstance(cpu.spec, CpuSpec)
    if cpu.spec.has_igpu:
        return _passed(
            rule_id,
            rule_name,
            "CPU provides integrated graphics; iGPU mode satisfied.",
            [cpu.id],
        )
    return _failed(
        rule_id,
        rule_name,
        "gpu_mode=integrated requires CPU.has_igpu=true, but CPU has no iGPU.",
        [cpu.id],
    )


def check_r7_discrete_gpu_present(build: Build) -> CompatibilityCheck:
    """When gpu_mode == DISCRETE, a GPU component must be present.

    integrated / none modes are vacuous passes (R6 covers iGPU correctness).
    """
    rule_id, rule_name = "R7", "discrete_gpu_present"
    if build.gpu_mode != GpuMode.DISCRETE:
        return _passed(
            rule_id,
            rule_name,
            f"gpu_mode={build.gpu_mode.value}; discrete GPU requirement not applicable.",
            [],
        )
    gpu = build.items.get(ComponentType.GPU)
    if gpu is None:
        return _failed(
            rule_id,
            rule_name,
            "gpu_mode=discrete requires a GPU component, but none is present.",
            [],
        )
    return _passed(
        rule_id,
        rule_name,
        "Discrete GPU present.",
        [gpu.id],
    )


CRITICAL_RULES = [
    check_r1_cpu_mb_socket,
    check_r2_ram_generation,
    check_r3_ram_slot_count,
    check_r4_psu_wattage,
    check_r5_mb_case_form_factor,
    check_r6_integrated_gpu_requirement,
    check_r7_discrete_gpu_present,
]
