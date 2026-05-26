"""Unit tests for the LLM-backed Explainer."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

import pc_agent.agents as agents_pkg
from pc_agent.agents.llm_explainer import build_prompt, llm_explain
from pc_agent.db import Repository, seed_db
from pc_agent.llm import FakeLLMClient, LLMError
from pc_agent.models.enums import Usage
from pc_agent.models.requirement import UserRequirement
from pc_agent.orchestrator import recommend


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded_repo(tmp_path):
    db = tmp_path / "lx.db"
    seed_db(db)
    r = Repository(db)
    yield r
    r.close()


def _gaming_req() -> UserRequirement:
    return UserRequirement(
        budget_twd=50_000, usage=Usage.GAMING, raw_input="50k gaming",
    )


def _baseline_report(repo):
    """Build a real RecommendationReport from the seeded DB without LLM."""
    return recommend(_gaming_req(), repo)


# ---------------------------------------------------------------------------
# Build is not mutated by the LLM-backed explainer
# ---------------------------------------------------------------------------

def test_llm_explainer_does_not_mutate_build(seeded_repo):
    base = _baseline_report(seeded_repo)
    fake = FakeLLMClient(canned_text="這是一台不錯的 50K 遊戲機，重點放在 GPU 與 CPU 平衡。")
    # Re-run the pipeline through the orchestrator with the LLM injected.
    out = recommend(_gaming_req(), seeded_repo, llm_client=fake)
    assert out.build == base.build
    # And nothing else structural changes.
    assert out.user_requirement == base.user_requirement
    assert out.compatibility == base.compatibility
    assert out.per_item_explanation == base.per_item_explanation
    assert out.selection_notes == base.selection_notes
    # Only overall_summary differs.
    assert out.overall_summary != base.overall_summary
    assert "50K 遊戲機" in out.overall_summary


# ---------------------------------------------------------------------------
# Prompt contains required facts
# ---------------------------------------------------------------------------

def test_prompt_contains_selected_components_prices_warnings_and_notes(seeded_repo):
    base = _baseline_report(seeded_repo)
    prompt = build_prompt(base)

    # Selected components appear by brand+model.
    for ctype, comp in base.build.items.items():
        if comp is None:
            continue
        assert comp.model in prompt, f"prompt missing {comp.model}"

    # Total price + budget.
    assert f"{base.build.total_price_twd:,}" in prompt
    assert f"{base.user_requirement.budget_twd:,}" in prompt

    # Seed-fallback disclaimer rule mentioned.
    assert "seed_fallback" in prompt or "seed price" in prompt.lower()

    # not_verified warnings (W1..W5 always appear in MVP).
    assert "not_verified" in prompt.lower() or "未驗證" in prompt

    # upgrade_notes — gaming 50k seed produces at least one upgrade.
    if base.build.upgrade_notes:
        for note in base.build.upgrade_notes:
            # The note text or its key fragments should appear in the prompt.
            # Looking for a stable fragment.
            assert "upgrade" in prompt.lower() or "升級" in prompt


def test_llm_is_invoked_with_a_single_text_call(seeded_repo):
    fake = FakeLLMClient(canned_text="說明。")
    recommend(_gaming_req(), seeded_repo, llm_client=fake)
    text_calls = [c for c in fake.calls if c[0] == "text"]
    assert len(text_calls) == 1


# ---------------------------------------------------------------------------
# Fallback behaviour on LLM failure
# ---------------------------------------------------------------------------

class _AlwaysFailingClient:
    @property
    def provider_name(self) -> str:
        return "failing"

    def generate_text(self, prompt: str) -> str:
        raise LLMError("simulated outage")

    def generate_json(self, prompt: str, schema_name=None) -> dict:
        raise LLMError("simulated outage")


def test_llm_failure_falls_back_to_rule_based_explainer(seeded_repo, capsys):
    base = _baseline_report(seeded_repo)
    out = recommend(_gaming_req(), seeded_repo, llm_client=_AlwaysFailingClient())
    # overall_summary equals the rule-based output.
    assert out.overall_summary == base.overall_summary
    # Build / compat unchanged too.
    assert out.build == base.build
    # A warning was written to stderr.
    captured = capsys.readouterr()
    assert "fallback" in captured.err.lower() or "rule-based" in captured.err.lower()


def test_empty_llm_response_falls_back_to_rule_based(seeded_repo, capsys):
    base = _baseline_report(seeded_repo)
    fake = FakeLLMClient(canned_text="   ")  # whitespace-only
    out = recommend(_gaming_req(), seeded_repo, llm_client=fake)
    assert out.overall_summary == base.overall_summary
    captured = capsys.readouterr()
    assert "fallback" in captured.err.lower() or "rule-based" in captured.err.lower()


def test_unexpected_exception_also_falls_back(seeded_repo, capsys):
    class _Boom:
        @property
        def provider_name(self): return "boom"
        def generate_text(self, prompt):
            raise RuntimeError("unexpected library bug")
        def generate_json(self, prompt, schema_name=None):
            raise RuntimeError("unexpected library bug")

    base = _baseline_report(seeded_repo)
    out = recommend(_gaming_req(), seeded_repo, llm_client=_Boom())
    assert out.overall_summary == base.overall_summary
    captured = capsys.readouterr()
    assert "fallback" in captured.err.lower() or "rule-based" in captured.err.lower()


# ---------------------------------------------------------------------------
# Import hygiene
# ---------------------------------------------------------------------------

def test_explainer_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.forum_pipeline",
        "pc_agent.background",
        "hermes",
        "requests",
        "httpx",
    )
    agents_dir = Path(agents_pkg.__file__).parent
    files = [agents_dir / "explainer.py", agents_dir / "llm_explainer.py"]
    offenders: list[str] = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
