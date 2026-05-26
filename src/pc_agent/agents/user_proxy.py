"""UserProxy Agent: natural-language text → UserRequirement.

Three-layer strategy (per spec):

  1. Rule-based parser (regex + keyword tables; offline).
  2. Optional LLM fallback for missing critical fields (LLMClient injected).
  3. Pydantic schema validation; budget / usage missing ⇒ clear error.

The CLI passes no LLM client in MVP (no real adapter exists yet), so only
layer 1 and 3 run by default. Tests inject FakeLLMClient to cover layer 2.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from pc_agent.llm import LLMClient, LLMError
from pc_agent.models.enums import (
    CpuBrandPref,
    DiscreteGpuNeed,
    GpuBrandPref,
    Usage,
)
from pc_agent.models.requirement import UserRequirement


class UserProxyError(Exception):
    """Raised when natural-language input cannot be converted into a
    well-formed UserRequirement (missing budget or usage, schema failure)."""


# ---------------------------------------------------------------------------
# Chinese numeral helper
# ---------------------------------------------------------------------------

_CN_DIGITS: dict[str, int] = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "兩": 2,
}


def _parse_cn_int(s: str) -> int | None:
    """Parse a Chinese numeral 1–99 (e.g. '三' → 3, '十' → 10, '二十' → 20,
    '十五' → 15, '三十五' → 35). Returns None for unsupported forms."""
    s = s.strip()
    if not s:
        return None
    if s == "十":
        return 10
    if "十" in s:
        head, tail = s.split("十", 1)
        tens = 1 if head == "" else _CN_DIGITS.get(head)
        ones = 0 if tail == "" else _CN_DIGITS.get(tail)
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if len(s) == 1:
        return _CN_DIGITS.get(s)
    return None


# ---------------------------------------------------------------------------
# Field extractors — each returns the value or None.
# ---------------------------------------------------------------------------

def _extract_budget(text: str) -> int | None:
    """Return budget in TWD, or None if no plausible candidate found.

    Candidate priorities (lower is better):
      1. 預算-anchored patterns        (e.g. "預算 50000", "預算 5萬", "預算 50k", "預算三萬").
      2. Free-standing 萬/万 patterns  (e.g. "5萬", "三萬").
      3. Free-standing k / K          where the magnitude is ≥ 10 (avoids "2K"/"4K" resolutions).
      4. Bare 5–8 digit numbers       (treated as TWD; ≥ 10,000 floor).
    """
    candidates: list[tuple[int, int]] = []  # (priority, value)

    # ---- priority 1: 預算 ………………………………………………………………………………
    for m in re.finditer(r"預算[\s:：]*([0-9]+)\s*[萬万]", text):
        candidates.append((1, int(m.group(1)) * 10_000))
    for m in re.finditer(r"預算[\s:：]*([一二三四五六七八九十兩]+)\s*[萬万]", text):
        n = _parse_cn_int(m.group(1))
        if n is not None:
            candidates.append((1, n * 10_000))
    for m in re.finditer(r"預算[\s:：]*([0-9]+)\s*[kK]\b", text):
        candidates.append((1, int(m.group(1)) * 1_000))
    for m in re.finditer(r"預算[\s:：]*([0-9]{4,})", text):
        candidates.append((1, int(m.group(1))))

    # ---- priority 2: free-standing 萬 ……………………………………………………
    for m in re.finditer(r"([0-9]+)\s*[萬万]", text):
        candidates.append((2, int(m.group(1)) * 10_000))
    for m in re.finditer(r"([一二三四五六七八九十兩]+)\s*[萬万]", text):
        n = _parse_cn_int(m.group(1))
        if n is not None:
            candidates.append((2, n * 10_000))

    # ---- priority 3: free-standing k/K (≥ 10k only) ……………………………
    for m in re.finditer(r"\b([0-9]+)\s*[kK]\b", text):
        n = int(m.group(1))
        if n >= 10:
            candidates.append((3, n * 1_000))

    # ---- priority 4: bare 5–8 digit numbers (≥ 10,000) ……………………
    for m in re.finditer(r"\b([0-9]{5,8})\b", text):
        candidates.append((4, int(m.group(1))))

    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


def _extract_usage(text: str) -> Usage | None:
    """Decide usage using primary-marker hierarchy:

      1. Explicit gaming-primary marker ('主要玩遊戲', '遊戲為主', …) → gaming.
      2. Explicit office-primary marker ('辦公為主', '主要辦公', …)   → office.
      3. Otherwise, count keyword classes:
         * gaming only            → gaming.
         * office only            → office.
         * both, with a light-gaming hint ('輕度遊戲', '偶爾玩遊戲', …)
           → office (caller separately extracts light_gaming into
             discrete_gpu_needs).
         * both, no light-gaming hint → raise UserProxyError asking the user
           to disambiguate. We do not guess.
    """
    gaming_primary = re.search(
        r"主要(?:玩|打|跑)?\s*(?:遊戲|game|gaming)|遊戲為主|gaming\s*為主|主玩",
        text,
        re.IGNORECASE,
    )
    if gaming_primary:
        return Usage.GAMING

    office_primary = re.search(
        r"主要(?:辦公|文書|office)|辦公為主|文書為主|主要文書",
        text,
        re.IGNORECASE,
    )
    if office_primary:
        return Usage.OFFICE

    has_gaming = bool(re.search(r"遊戲|gaming|\bgame\b|打電動", text, re.IGNORECASE))
    has_office = bool(re.search(r"辦公|文書|office|上網|工作用", text, re.IGNORECASE))

    if has_gaming and has_office:
        light_gaming = re.search(
            r"輕度遊戲|輕遊戲|偶爾(?:玩遊戲|玩game|gaming|遊戲|打遊戲)",
            text,
            re.IGNORECASE,
        )
        if light_gaming:
            return Usage.OFFICE
        raise UserProxyError(
            "Both gaming and office intent mentioned but neither is identified "
            "as the primary use. Please clarify with phrases like '主要玩遊戲', "
            "'辦公為主', or '辦公偶爾玩遊戲'."
        )

    if has_gaming:
        return Usage.GAMING
    if has_office:
        return Usage.OFFICE
    return None


def _extract_preferences(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    low = text.lower()

    if any(k in text for k in ("安靜", "靜音", "低噪")) or "quiet" in low:
        out["prefer_quiet"] = True

    if (
        any(k in text for k in ("省電", "低功耗", "低耗電", "省功耗"))
        or "low power" in low
        or "low-power" in low
    ):
        out["prefer_low_power"] = True

    # RGB — negation first.
    if re.search(r"(不要|不需要|不想要|別要|沒有|no)\s*rgb", text, re.IGNORECASE):
        out["prefer_rgb"] = False
    elif re.search(r"\brgb\b|炫彩|燈光", text, re.IGNORECASE):
        out["prefer_rgb"] = True

    # Peripherals — negation cases are checked before positive ones so
    # "不含螢幕" doesn't accidentally trigger the positive '含螢幕' branch.
    if re.search(r"不含螢幕|不要螢幕|不要周邊|不需周邊|無周邊|只要主機|主機而已", text):
        out["needs_peripherals"] = False
    elif re.search(r"含螢幕|包含螢幕|含鍵鼠|含周邊|包含周邊|含螢幕鍵鼠", text):
        out["needs_peripherals"] = True

    return out


def _extract_brand_prefs(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    low = text.lower()

    # ---- CPU brand ………………………………………………………………………………………
    if re.search(r"intel|英特爾|\bi[3579]\b|i[3579][\s-]?\d|core\s*i[3579]", low):
        out["cpu_brand_pref"] = CpuBrandPref.INTEL
    elif re.search(r"amd\s*(cpu|處理器)|ryzen|\br[3579]\b", low):
        out["cpu_brand_pref"] = CpuBrandPref.AMD

    # ---- GPU brand ……………………………………………………………………………………
    if re.search(r"nvidia|輝達|n\s*卡|geforce|rtx\b|gtx\b", low):
        out["gpu_brand_pref"] = GpuBrandPref.NVIDIA
    elif re.search(r"amd\s*(gpu|顯卡)|radeon|a\s*卡|\brx\s*\d", low):
        out["gpu_brand_pref"] = GpuBrandPref.AMD

    return out


def _extract_discrete_gpu_needs(text: str) -> list[DiscreteGpuNeed]:
    needs: list[DiscreteGpuNeed] = []

    if any(k in text for k in ("輕度遊戲", "輕遊戲", "偶爾玩遊戲", "偶爾遊戲")) or "light gaming" in text.lower():
        needs.append(DiscreteGpuNeed.LIGHT_GAMING)

    if any(k in text for k in ("剪片", "剪輯", "影片剪輯", "視訊剪輯")) or "video editing" in text.lower():
        needs.append(DiscreteGpuNeed.VIDEO_EDITING)

    if re.search(r"\bAI\b|CUDA|深度學習|機器學習|\bML\b|推論", text, re.IGNORECASE):
        needs.append(DiscreteGpuNeed.AI_CUDA)

    if any(k in text for k in ("多螢幕", "雙螢幕", "兩個螢幕", "三個螢幕", "多個螢幕")) or re.search(r"multi[- ]monitor", text, re.IGNORECASE):
        needs.append(DiscreteGpuNeed.MULTI_MONITOR)

    if "GPU 加速" in text or "GPU加速" in text or re.search(r"gpu\s*acceleration", text, re.IGNORECASE):
        needs.append(DiscreteGpuNeed.GPU_ACCELERATION)

    # de-duplicate while preserving order
    seen: set[DiscreteGpuNeed] = set()
    deduped: list[DiscreteGpuNeed] = []
    for n in needs:
        if n not in seen:
            deduped.append(n)
            seen.add(n)
    return deduped


# ---------------------------------------------------------------------------
# Layer composition
# ---------------------------------------------------------------------------

def _rule_based_fields(text: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    budget = _extract_budget(text)
    if budget is not None:
        fields["budget_twd"] = budget
    usage = _extract_usage(text)
    if usage is not None:
        fields["usage"] = usage
    fields.update(_extract_preferences(text))
    fields.update(_extract_brand_prefs(text))
    dgpu = _extract_discrete_gpu_needs(text)
    if dgpu:
        fields["discrete_gpu_needs"] = dgpu
    return fields


def _llm_fields(client: LLMClient, text: str, missing: list[str]) -> dict[str, Any]:
    """Ask the LLM for help filling in missing fields.

    Real adapters would put schema-constrained generation here. The fake
    adapter just returns its canned JSON. We only trust keys we asked for.
    """
    prompt = (
        "Extract a PC-build UserRequirement from the user's text. "
        f"Return JSON with the missing keys: {missing}.\n\n"
        f"User text: {text}\n"
    )
    try:
        raw = client.generate_json(prompt, schema_name="UserRequirement")
    except LLMError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in missing if k in raw}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse(text: str, llm_client: LLMClient | None = None) -> UserRequirement:
    """Convert free-form natural language into a validated UserRequirement.

    Raises UserProxyError with a human-readable message when budget or usage
    cannot be determined, or when the assembled dict fails Pydantic validation.
    """
    if not text or not text.strip():
        raise UserProxyError("Empty input; please describe your build (budget + usage).")

    fields = _rule_based_fields(text)

    # Layer 2 — LLM fallback only for what's missing.
    if llm_client is not None:
        missing = [k for k in ("budget_twd", "usage") if fields.get(k) is None]
        if missing:
            for k, v in _llm_fields(llm_client, text, missing).items():
                if fields.get(k) is None:
                    fields[k] = v

    # Layer 3 — schema enforcement.
    if fields.get("budget_twd") is None:
        raise UserProxyError(
            "Could not extract a budget. Please include an amount, e.g. "
            "'預算 50000', '50k', or '5萬'."
        )
    if fields.get("usage") is None:
        raise UserProxyError(
            "Could not determine usage. Please mention 'gaming' or 'office' "
            "(or Chinese equivalents '遊戲' / '辦公')."
        )

    fields["raw_input"] = text
    try:
        return UserRequirement.model_validate(fields)
    except ValidationError as exc:
        raise UserProxyError(
            f"Constructed requirement failed validation: {exc}"
        ) from exc
