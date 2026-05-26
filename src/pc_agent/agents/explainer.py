"""Non-LLM Explainer.

Rule-based — no LLM, no network. Builds a `RecommendationReport` from a
finished `Build` + `CompatibilityReport`, and renders it as plain text for
the CLI.

The full LLM-backed Explainer arrives in a later milestone; until then this
deterministic version keeps the end-to-end pipeline runnable and testable.
"""

from __future__ import annotations

from datetime import datetime

from pc_agent.db.repository import Repository
from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityReport
from pc_agent.models.enums import (
    BudgetRangeFlag,
    BudgetWarning,
    ComponentType,
    CoolerStatus,
    EvidenceSourceType,
    GpuMode,
    RuleStatus,
    SelectionNote,
)
from pc_agent.models.report import Evidence, RecommendationReport
from pc_agent.models.requirement import UserRequirement

# Display order for the per-item section.
_DISPLAY_ORDER: list[ComponentType] = [
    ComponentType.CPU,
    ComponentType.GPU,
    ComponentType.MB,
    ComponentType.RAM,
    ComponentType.SSD,
    ComponentType.PSU,
    ComponentType.CASE,
    ComponentType.COOLER,
]

_FORUM_BACKED_MIN_EVIDENCE = 2
_FORUM_BACKED_MIN_SCORE = 0.55

_SEED_FALLBACK_DISCLAIMER = (
    "sample seed price, may not reflect real-time market price"
)


def explain(
    requirement: UserRequirement,
    build_obj: Build,
    compatibility: CompatibilityReport,
    repo: Repository,
    *,
    budget_range_flag: BudgetRangeFlag = BudgetRangeFlag.OPTIMAL,
) -> RecommendationReport:
    per_item: dict[ComponentType, str] = {}
    evidences: dict[ComponentType, list[Evidence]] = {}
    selection_notes: dict[ComponentType, SelectionNote] = {}

    for ctype, comp in build_obj.items.items():
        if comp is None:
            per_item[ctype], evidences[ctype], note = _explain_absent(
                ctype, build_obj
            )
            selection_notes[ctype] = note
            continue

        eff = repo.get_effective_price_for_component(comp.id)
        price_label, ev_list = _price_evidence(eff)
        fs = repo.get_forum_score_by_component_id(comp.id)

        if (
            fs is not None
            and fs.evidence_count >= _FORUM_BACKED_MIN_EVIDENCE
            and fs.final_forum_score >= _FORUM_BACKED_MIN_SCORE
        ):
            selection_notes[ctype] = SelectionNote.FORUM_BACKED
            ev_list.append(
                Evidence(
                    source_type=EvidenceSourceType.FORUM_COMMENT,
                    source_ref=f"evidence_count={fs.evidence_count}",
                    snippet=None,
                    weight=fs.final_forum_score,
                    timestamp=fs.computed_at,
                )
            )
        else:
            selection_notes[ctype] = SelectionNote.SPEC_BASED

        per_item[ctype] = f"{comp.brand} {comp.model} — {price_label}"
        evidences[ctype] = ev_list

    return RecommendationReport(
        user_requirement=requirement,
        build=build_obj,
        compatibility=compatibility,
        per_item_explanation=per_item,
        overall_summary=_summary(requirement, build_obj, compatibility),
        evidences=evidences,
        budget_message=_budget_message(requirement, build_obj, budget_range_flag),
        selection_notes=selection_notes,
    )


# ---------------------------------------------------------------------------
# Per-item helpers
# ---------------------------------------------------------------------------

def _explain_absent(
    ctype: ComponentType, build_obj: Build
) -> tuple[str, list[Evidence], SelectionNote]:
    if ctype == ComponentType.GPU and build_obj.gpu_mode == GpuMode.INTEGRATED:
        cpu = build_obj.items.get(ComponentType.CPU)
        cpu_label = f"{cpu.brand} {cpu.model}" if cpu is not None else "CPU"
        text = (
            f"Integrated graphics on {cpu_label}; no discrete GPU needed for this usage."
        )
        return text, [], SelectionNote.INTEGRATED_GRAPHICS

    if ctype == ComponentType.COOLER and build_obj.cooler_status == CoolerStatus.STOCK_INCLUDED:
        return (
            "Stock cooler bundled with CPU; no separate cooler required.",
            [],
            SelectionNote.SPEC_BASED,
        )

    if ctype == ComponentType.COOLER and build_obj.cooler_status == CoolerStatus.NOT_REQUIRED:
        return (
            "Cooler not required for this build (special case).",
            [],
            SelectionNote.SPEC_BASED,
        )

    # Fallback — component missing without an explicit story.
    return f"No {ctype.value} selected.", [], SelectionNote.FALLBACK


def _price_evidence(eff) -> tuple[str, list[Evidence]]:
    if eff is None:
        return "price unknown", []
    if eff.source == "seed_fallback":
        label = f"{eff.price_twd} TWD ({_SEED_FALLBACK_DISCLAIMER})"
    else:
        freshness = "fresh" if eff.is_fresh else "stale"
        label = f"{eff.price_twd} TWD (source: {eff.source}, {freshness})"
    ev = Evidence(
        source_type=EvidenceSourceType.PRICE,
        source_ref=eff.source,
        snippet=None,
        weight=1.0 if eff.is_fresh else 0.5,
        timestamp=eff.fetched_at,
    )
    return label, [ev]


# ---------------------------------------------------------------------------
# Summary & messages
# ---------------------------------------------------------------------------

def _summary(
    requirement: UserRequirement,
    build_obj: Build,
    compatibility: CompatibilityReport,
) -> str:
    lines = [
        (
            f"Total: {build_obj.total_price_twd:,} TWD / budget "
            f"{requirement.budget_twd:,} TWD "
            f"({build_obj.budget_utilization * 100:.0f}% utilisation)"
        ),
        f"usage: {requirement.usage.value}",
        f"gpu_mode: {build_obj.gpu_mode.value}",
        f"cooler_status: {build_obj.cooler_status.value}",
    ]
    if compatibility.has_critical_error:
        lines.append(
            "WARNING: critical compatibility errors present — build is NOT safe to assemble."
        )
    if compatibility.not_verified_count > 0:
        lines.append(
            f"{compatibility.not_verified_count} compatibility rule(s) "
            f"flagged not_verified in MVP."
        )
    if requirement.needs_peripherals:
        lines.append(
            "MVP currently recommends PC tower only; peripherals are not "
            "included yet."
        )
    return "\n".join(lines)


def _budget_message(
    requirement: UserRequirement,
    build_obj: Build,
    budget_range_flag: BudgetRangeFlag,
) -> str | None:
    parts: list[str] = []
    if budget_range_flag in (
        BudgetRangeFlag.SUBOPTIMAL_LOW,
        BudgetRangeFlag.SUBOPTIMAL_HIGH,
    ):
        parts.append(
            f"Budget {requirement.budget_twd:,} TWD is in the suboptimal range; "
            f"MVP best supports 20,000–60,000 TWD."
        )
    if build_obj.budget_warning == BudgetWarning.LOW_UTILIZATION:
        if requirement.usage.value == "office":
            parts.append(
                "Build uses < 85% of budget. Office usage does not need a full "
                "spend; remaining budget is preserved as upgrade headroom."
            )
        else:
            parts.append(
                "Build uses < 85% of budget. Consider redirecting headroom into "
                "GPU or CPU at the next iteration."
            )
    return "\n".join(parts) if parts else None


# ---------------------------------------------------------------------------
# Text rendering for CLI output
# ---------------------------------------------------------------------------

def render_text(report: RecommendationReport) -> str:
    out: list[str] = []
    bar = "=" * 64
    out.append(bar)
    out.append("PC Builder Recommendation")
    out.append(bar)
    out.append(report.overall_summary)
    out.append("")
    out.append("Selected components:")
    for ctype in _DISPLAY_ORDER:
        explanation = report.per_item_explanation.get(ctype)
        if explanation is None:
            continue
        note = report.selection_notes.get(ctype)
        note_str = note.value if note is not None else "—"
        out.append(f"  [{ctype.value:6s}] {explanation}")
        out.append(f"           note: {note_str}")

    if report.budget_message:
        out.append("")
        out.append("Budget notes:")
        for line in report.budget_message.splitlines():
            out.append(f"  {line}")

    if report.build.upgrade_notes:
        out.append("")
        out.append("Upgrade pass:")
        for note in report.build.upgrade_notes:
            out.append(f"  • {note}")

    warning_checks = [
        c
        for c in report.compatibility.checks
        if c.status in (RuleStatus.WARNING, RuleStatus.NOT_VERIFIED)
    ]
    if warning_checks:
        out.append("")
        out.append("Compatibility warnings (not blocking):")
        for c in warning_checks:
            out.append(f"  {c.rule_id} {c.rule_name}: {c.message}")

    out.append("")
    out.append(f"Generated at: {report.generated_at.isoformat()}")
    return "\n".join(out)


# Suppress unused-imports complaint in strict environments.
_ = datetime
