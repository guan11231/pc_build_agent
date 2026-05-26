"""Unit tests for the UserProxy Agent (natural language → UserRequirement)."""

from __future__ import annotations

from pathlib import Path

import pytest

import pc_agent.agents as agents_pkg
import pc_agent.llm as llm_pkg
from pc_agent.agents import UserProxyError, parse
from pc_agent.llm import FakeLLMClient, LLMClient
from pc_agent.models.enums import (
    CpuBrandPref,
    DiscreteGpuNeed,
    GpuBrandPref,
    Usage,
)


# ---------------------------------------------------------------------------
# 1. Baseline: budget + usage
# ---------------------------------------------------------------------------

def test_parse_baseline_budget_and_gaming():
    r = parse("預算 50000，主要玩遊戲")
    assert r.budget_twd == 50_000
    assert r.usage is Usage.GAMING
    assert r.raw_input == "預算 50000，主要玩遊戲"


# ---------------------------------------------------------------------------
# 2. Budget formats: 50k, 5萬, 三萬, 30k
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text, expected",
    [
        ("50k 預算遊戲機", 50_000),
        ("預算 50k gaming", 50_000),
        ("5萬遊戲機", 50_000),
        ("預算 5萬 玩遊戲", 50_000),
        ("三萬 辦公", 30_000),
        ("預算三萬 辦公", 30_000),
        ("30k 辦公", 30_000),
    ],
)
def test_parse_budget_formats(text, expected):
    r = parse(text)
    assert r.budget_twd == expected


def test_parse_ignores_resolution_like_2k():
    # "2K 遊戲" is screen resolution, not budget. Real budget is 50000.
    r = parse("預算 50000，主要玩 2K 遊戲")
    assert r.budget_twd == 50_000


# ---------------------------------------------------------------------------
# 3. Usage: office variants
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["三萬 辦公機", "三萬 文書機", "預算 30000 office build"])
def test_parse_office_usage(text):
    r = parse(text)
    assert r.usage is Usage.OFFICE


# ---------------------------------------------------------------------------
# 4. prefer_quiet
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "預算 50000 gaming，希望安靜一點",
        "預算 50000 gaming，要靜音",
        "預算 50000 quiet gaming build",
    ],
)
def test_parse_prefer_quiet(text):
    r = parse(text)
    assert r.prefer_quiet is True


# ---------------------------------------------------------------------------
# 5. prefer_low_power
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "預算 30000 辦公，要省電",
        "預算 30000 office，希望低功耗",
        "預算 30000 office low power",
    ],
)
def test_parse_prefer_low_power(text):
    r = parse(text)
    assert r.prefer_low_power is True


# ---------------------------------------------------------------------------
# 6. RGB — positive AND negation
# ---------------------------------------------------------------------------

def test_parse_rgb_positive():
    r = parse("預算 50000 gaming，要 RGB 燈光")
    assert r.prefer_rgb is True


def test_parse_rgb_negation_overrides_positive_mention():
    r = parse("預算 50000 gaming，不要 RGB")
    assert r.prefer_rgb is False


def test_parse_rgb_default_when_not_mentioned():
    r = parse("預算 50000 gaming")
    assert r.prefer_rgb is False  # UserRequirement default


# ---------------------------------------------------------------------------
# 7. CPU brand preference
# ---------------------------------------------------------------------------

def test_parse_cpu_intel():
    assert parse("預算 50000 gaming，要 Intel 處理器").cpu_brand_pref is CpuBrandPref.INTEL


def test_parse_cpu_intel_via_i_series():
    assert parse("預算 50000 gaming，i5 cpu").cpu_brand_pref is CpuBrandPref.INTEL


def test_parse_cpu_amd():
    assert parse("預算 50000 gaming，AMD CPU").cpu_brand_pref is CpuBrandPref.AMD


def test_parse_cpu_amd_via_ryzen():
    assert parse("預算 50000 gaming，Ryzen 即可").cpu_brand_pref is CpuBrandPref.AMD


# ---------------------------------------------------------------------------
# 8. GPU brand preference
# ---------------------------------------------------------------------------

def test_parse_gpu_nvidia():
    assert parse("預算 50000 遊戲機，N卡").gpu_brand_pref is GpuBrandPref.NVIDIA


def test_parse_gpu_nvidia_via_rtx():
    assert parse("預算 50000 gaming，要 RTX 系列").gpu_brand_pref is GpuBrandPref.NVIDIA


def test_parse_gpu_amd():
    assert parse("預算 50000 gaming，AMD 顯卡").gpu_brand_pref is GpuBrandPref.AMD


def test_parse_gpu_amd_via_a_card():
    assert parse("預算 50000 gaming，A卡").gpu_brand_pref is GpuBrandPref.AMD


# ---------------------------------------------------------------------------
# 9. Office discrete_gpu_needs
# ---------------------------------------------------------------------------

def test_parse_office_multi_monitor():
    r = parse("辦公但需要多螢幕，預算 30000")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.MULTI_MONITOR in r.discrete_gpu_needs


def test_parse_office_video_editing():
    r = parse("辦公兼影片剪輯，預算 50000")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.VIDEO_EDITING in r.discrete_gpu_needs


def test_parse_office_ai_cuda():
    r = parse("辦公主要做 AI 推論，CUDA 加速，預算 60000")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.AI_CUDA in r.discrete_gpu_needs


def test_parse_office_light_gaming():
    r = parse("辦公偶爾玩遊戲，預算 40000")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.LIGHT_GAMING in r.discrete_gpu_needs


def test_parse_office_gpu_acceleration():
    r = parse("辦公需要 GPU 加速，預算 50000")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.GPU_ACCELERATION in r.discrete_gpu_needs


# ---------------------------------------------------------------------------
# 10 & 11. Missing budget / usage → clear UserProxyError
# ---------------------------------------------------------------------------

def test_parse_raises_on_missing_budget():
    with pytest.raises(UserProxyError) as exc:
        parse("我想要一台 gaming 主機")
    assert "budget" in str(exc.value).lower()


def test_parse_raises_on_missing_usage():
    with pytest.raises(UserProxyError) as exc:
        parse("預算 50000")
    assert "usage" in str(exc.value).lower()


def test_parse_raises_on_empty_input():
    with pytest.raises(UserProxyError):
        parse("")


# ---------------------------------------------------------------------------
# 12. FakeLLMClient fallback fills in missing fields
# ---------------------------------------------------------------------------

def test_parse_uses_llm_fallback_for_missing_critical_fields():
    text = "I'd like a build"  # no budget, no usage extractable
    fake = FakeLLMClient(canned_json={"budget_twd": 50_000, "usage": "gaming"})
    r = parse(text, llm_client=fake)
    assert r.budget_twd == 50_000
    assert r.usage is Usage.GAMING
    # LLM was consulted once (json mode).
    assert any(call[0] == "json" for call in fake.calls)


def test_parse_only_calls_llm_when_rule_based_misses_something():
    fake = FakeLLMClient(canned_json={"budget_twd": 0, "usage": "office"})  # would clobber
    r = parse("預算 50000 gaming", llm_client=fake)
    assert r.budget_twd == 50_000
    assert r.usage is Usage.GAMING
    assert fake.calls == []  # never called — rule-based already covered both


def test_parse_llm_fallback_only_fills_keys_it_was_asked_about():
    # LLM returns extra noise; UserProxy ignores anything outside `missing`.
    fake = FakeLLMClient(
        canned_json={"budget_twd": 50_000, "usage": "gaming", "prefer_quiet": True}
    )
    r = parse("hello there", llm_client=fake)
    # prefer_quiet stays at the model default — we never asked the LLM for it.
    assert r.prefer_quiet is False


# ---------------------------------------------------------------------------
# raw_input is preserved verbatim
# ---------------------------------------------------------------------------

def test_parse_preserves_raw_input():
    text = "預算 50000，主要玩 2K 遊戲，希望安靜一點，不要 RGB"
    assert parse(text).raw_input == text


# ---------------------------------------------------------------------------
# Import hygiene
# ---------------------------------------------------------------------------

def test_user_proxy_and_llm_have_no_forbidden_imports():
    """UserProxy and the LLM core (client interface, config, fake client)
    must stay free of crawler/parser/network imports. `openai_compatible.py`
    is the adapter and is allowed to import openai — it's excluded from
    this scan."""
    forbidden = (
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.forum_pipeline",
        "pc_agent.background",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
    )
    files: list[Path] = []
    # All agents/*.py except llm_explainer (which legitimately uses pc_agent.llm).
    agents_dir = Path(agents_pkg.__file__).parent
    files.extend(p for p in agents_dir.glob("*.py") if p.name != "llm_explainer.py")
    # Core llm module — exclude the openai adapter.
    llm_dir = Path(llm_pkg.__file__).parent
    files.extend(p for p in llm_dir.glob("*.py") if p.name != "openai_compatible.py")

    offenders: list[str] = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders


def test_llm_client_is_abstract_cannot_instantiate():
    with pytest.raises(TypeError):
        LLMClient()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# Fix 1: Usage conflict resolution
# ---------------------------------------------------------------------------

def test_parse_usage_gaming_primary_wins_over_secondary_office():
    r = parse("預算 50000，主要玩遊戲，也會辦公")
    assert r.usage is Usage.GAMING


def test_parse_usage_office_primary_with_light_gaming():
    r = parse("預算 40000，辦公為主，偶爾玩遊戲")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.LIGHT_GAMING in r.discrete_gpu_needs


def test_parse_usage_ambiguous_office_and_gaming_raises():
    with pytest.raises(UserProxyError) as exc:
        parse("預算 50000，辦公和遊戲都要")
    assert "primary" in str(exc.value).lower() or "clarify" in str(exc.value).lower()


def test_parse_usage_implicit_light_gaming_resolves_to_office():
    # No primary marker, but the light-gaming hint disambiguates.
    r = parse("預算 40000，辦公主要做文書，輕度遊戲就好")
    assert r.usage is Usage.OFFICE
    assert DiscreteGpuNeed.LIGHT_GAMING in r.discrete_gpu_needs


# ---------------------------------------------------------------------------
# Fix 2: needs_peripherals
# ---------------------------------------------------------------------------

def test_parse_needs_peripherals_positive():
    r = parse("預算 50000 gaming，含螢幕")
    assert r.needs_peripherals is True


def test_parse_needs_peripherals_via_包含周邊():
    r = parse("預算 50000 gaming，包含周邊")
    assert r.needs_peripherals is True


def test_parse_needs_peripherals_negative_只要主機():
    r = parse("預算 50000 gaming，只要主機")
    assert r.needs_peripherals is False


def test_parse_needs_peripherals_negative_不含螢幕():
    r = parse("預算 50000 gaming，不含螢幕")
    assert r.needs_peripherals is False


def test_parse_needs_peripherals_defaults_false_when_unmentioned():
    r = parse("預算 50000 gaming")
    assert r.needs_peripherals is False  # model default
