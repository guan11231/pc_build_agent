"""LLM-backed Explainer.

Builds a structured prompt from the rule-based RecommendationReport,
asks the LLM to produce a Chinese natural-language summary, and replaces
`overall_summary` with the LLM output. Everything else — selected items,
selection_notes, evidences, compatibility — comes straight from the
rule-based explainer and is NOT touched by the LLM.

If the LLM call fails, we fall back to the rule-based report (writing a
warning to stderr so the CLI / cron can surface it). The CLI never
crashes because of LLM trouble.
"""

from __future__ import annotations

import sys

from pc_agent.agents.explainer import explain as rule_based_explain
from pc_agent.db.repository import Repository
from pc_agent.llm import LLMClient, LLMError
from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityReport
from pc_agent.models.enums import (
    BudgetRangeFlag,
    ComponentType,
    RuleStatus,
    SelectionNote,
)
from pc_agent.models.report import RecommendationReport
from pc_agent.models.requirement import UserRequirement

_SEED_FALLBACK_LABEL = "seed_fallback"


def llm_explain(
    requirement: UserRequirement,
    build_obj: Build,
    compatibility: CompatibilityReport,
    repo: Repository,
    *,
    llm_client: LLMClient,
    budget_range_flag: BudgetRangeFlag = BudgetRangeFlag.OPTIMAL,
) -> RecommendationReport:
    """Generate a RecommendationReport whose `overall_summary` is written
    by the LLM. All other fields are the rule-based outputs, unchanged."""

    base_report = rule_based_explain(
        requirement,
        build_obj,
        compatibility,
        repo,
        budget_range_flag=budget_range_flag,
    )

    prompt = build_prompt(base_report)

    try:
        nl_summary = llm_client.generate_text(prompt)
    except LLMError as exc:
        print(
            f"warning: LLM explainer failed ({exc}); using rule-based explainer.",
            file=sys.stderr,
        )
        return base_report
    except Exception as exc:  # noqa: BLE001 — defensive belt-and-braces
        print(
            f"warning: LLM explainer raised {type(exc).__name__}; "
            "using rule-based explainer.",
            file=sys.stderr,
        )
        return base_report

    if not nl_summary or not nl_summary.strip():
        print(
            "warning: LLM explainer returned empty text; using rule-based explainer.",
            file=sys.stderr,
        )
        return base_report

    # Replace ONLY the overall_summary. The build, compatibility, items,
    # prices, selection notes, and evidences are immutable from the LLM's
    # perspective.
    return base_report.model_copy(update={"overall_summary": nl_summary.strip()})


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

def build_prompt(report: RecommendationReport) -> str:
    """Render a structured prompt for the LLM. The shape is deterministic
    so tests can assert that the right facts are passed in."""
    req = report.user_requirement
    build = report.build
    compat = report.compatibility

    lines: list[str] = []
    lines.append(
        "你是一位幫使用者解釋 PC 推薦清單的助理。請用繁體中文寫一段自然的推薦說明（2~4 句），"
        "讓使用者快速理解這套組合的特色。"
    )
    lines.append("")
    lines.append("【規則】")
    lines.append("1. 不要新增不存在於下方清單的零件。")
    lines.append("2. 不要改變已選好的零件。")
    lines.append("3. 不要假裝有即時價格。")
    lines.append("4. 如果某零件的價格來源是 seed_fallback，必須在說明中提醒「sample seed price may not reflect real-time market price」。")
    lines.append("5. 如果有未驗證的相容性項目（not_verified），必須提醒使用者購買前自行確認。")
    lines.append("6. 如果有升級紀錄，請自然地解釋為什麼升級。")
    lines.append("")
    lines.append("【需求】")
    lines.append(f"預算: {req.budget_twd:,} TWD")
    lines.append(f"用途: {req.usage.value}")
    if req.discrete_gpu_needs:
        needs = ", ".join(n.value for n in req.discrete_gpu_needs)
        lines.append(f"獨顯需求: {needs}")
    if req.cpu_brand_pref.value != "none":
        lines.append(f"CPU 偏好: {req.cpu_brand_pref.value}")
    if req.gpu_brand_pref.value != "none":
        lines.append(f"GPU 偏好: {req.gpu_brand_pref.value}")
    if req.prefer_quiet:
        lines.append("偏好: 安靜")
    if req.prefer_low_power:
        lines.append("偏好: 低功耗")
    if req.needs_peripherals:
        lines.append("含周邊: 是（注意 MVP 僅推薦主機）")

    lines.append("")
    lines.append("【總價】")
    lines.append(
        f"{build.total_price_twd:,} TWD / 預算 {req.budget_twd:,} TWD "
        f"（{build.budget_utilization * 100:.0f}% 預算利用率）"
    )
    lines.append(f"GPU 模式: {build.gpu_mode.value}")
    lines.append(f"散熱: {build.cooler_status.value}")

    lines.append("")
    lines.append("【已選零件】")
    seed_fallback_components: list[str] = []
    for ctype in (
        ComponentType.CPU, ComponentType.GPU, ComponentType.MB, ComponentType.RAM,
        ComponentType.SSD, ComponentType.PSU, ComponentType.CASE, ComponentType.COOLER,
    ):
        comp = build.items.get(ctype)
        if comp is None:
            note = report.selection_notes.get(ctype, SelectionNote.SPEC_BASED)
            if note is SelectionNote.INTEGRATED_GRAPHICS:
                lines.append(f"- {ctype.value}: 內顯（CPU 提供）")
            elif ctype is ComponentType.COOLER:
                lines.append(f"- {ctype.value}: 盒裝散熱器，未額外採購")
            continue
        price_str = _component_price_for_prompt(report, ctype)
        if _is_seed_fallback(report, ctype):
            seed_fallback_components.append(comp.model)
        lines.append(f"- {ctype.value}: {comp.brand} {comp.model} ({price_str})")

    if seed_fallback_components:
        lines.append("")
        lines.append("【種子價格提醒】")
        lines.append(
            "以下零件使用 seed_fallback 價格："
            + ", ".join(seed_fallback_components)
        )
        lines.append("這些 sample seed price may not reflect real-time market price，請在說明中提醒使用者。")

    if build.upgrade_notes:
        lines.append("")
        lines.append("【升級紀錄】")
        for note in build.upgrade_notes:
            lines.append(f"- {note}")

    not_verified = [
        c for c in compat.checks if c.status is RuleStatus.NOT_VERIFIED
    ]
    if not_verified:
        lines.append("")
        lines.append("【未驗證的相容性項目】（請在說明中提醒使用者購買前自行確認）")
        for c in not_verified:
            lines.append(f"- {c.rule_id} {c.rule_name}")

    if report.budget_message:
        lines.append("")
        lines.append("【預算備註】")
        lines.append(report.budget_message)

    lines.append("")
    lines.append("請輸出推薦說明（純文字，繁體中文，2~4 句）:")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_seed_fallback(report: RecommendationReport, ctype: ComponentType) -> bool:
    for ev in report.evidences.get(ctype, []):
        if (ev.source_ref or "") == _SEED_FALLBACK_LABEL:
            return True
    return False


def _component_price_for_prompt(
    report: RecommendationReport, ctype: ComponentType
) -> str:
    """Render the price portion for a single component without leaking
    internal source labels; the LLM only needs to know whether it's a
    seed fallback (already surfaced above) and the amount."""
    text = report.per_item_explanation.get(ctype, "")
    if "—" in text:
        # rule-based renders 'Brand Model — <price>'; reuse the right half.
        return text.split("—", 1)[1].strip()
    return text


__all__ = ["build_prompt", "llm_explain"]
