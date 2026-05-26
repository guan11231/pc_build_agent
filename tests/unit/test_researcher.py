"""Unit tests for the Researcher Agent."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pc_agent.agents as agents_pkg
from pc_agent.agents.researcher import research
from pc_agent.db import Repository, seed_db
from pc_agent.models.component import Component, CpuSpec
from pc_agent.models.enums import ComponentType, Usage
from pc_agent.models.requirement import UserRequirement
from pc_agent.pricing import PriceRecord, make_price_record_id


def _seeded_repo(tmp_path) -> Repository:
    db = tmp_path / "researcher.db"
    seed_db(db)
    return Repository(db)


def _req(usage: Usage, *, budget: int = 50000, discrete_needs=None) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget,
        usage=usage,
        discrete_gpu_needs=discrete_needs or [],
        raw_input="x",
    )


# ---------------------------------------------------------------------------
# 1. Gaming candidate pool
# ---------------------------------------------------------------------------

def test_researcher_gaming_pool_has_all_required_types(tmp_path):
    repo = _seeded_repo(tmp_path)
    try:
        pool = research(_req(Usage.GAMING), repo)
    finally:
        repo.close()
    for ct in (
        ComponentType.CPU, ComponentType.GPU, ComponentType.MB,
        ComponentType.RAM, ComponentType.SSD, ComponentType.PSU,
        ComponentType.CASE, ComponentType.COOLER,
    ):
        assert pool.get(ct), f"gaming pool missing {ct.value}"


def test_researcher_gaming_pool_scores_are_in_unit_interval(tmp_path):
    repo = _seeded_repo(tmp_path)
    try:
        pool = research(_req(Usage.GAMING), repo)
    finally:
        repo.close()
    for scored_list in pool.values():
        for sc in scored_list:
            assert 0.0 <= sc.total_score <= 1.0


# ---------------------------------------------------------------------------
# 2. Office iGPU pool excludes discrete GPU and non-iGPU CPUs
# ---------------------------------------------------------------------------

def test_researcher_office_igpu_pool_has_no_discrete_gpu(tmp_path):
    repo = _seeded_repo(tmp_path)
    try:
        pool = research(_req(Usage.OFFICE), repo)
    finally:
        repo.close()
    assert pool.get(ComponentType.GPU) in (None, [])


def test_researcher_office_igpu_cpus_all_have_igpu(tmp_path):
    repo = _seeded_repo(tmp_path)
    try:
        pool = research(_req(Usage.OFFICE), repo)
    finally:
        repo.close()
    cpus = pool[ComponentType.CPU]
    assert cpus, "expected at least one iGPU-capable CPU in seed data"
    for sc in cpus:
        assert isinstance(sc.component.spec, CpuSpec)
        assert sc.component.spec.has_igpu is True


def test_researcher_office_dgpu_includes_gpu_only_when_explicitly_needed(tmp_path):
    repo = _seeded_repo(tmp_path)
    try:
        pool_plain = research(_req(Usage.OFFICE), repo)
        pool_dgpu = research(
            _req(Usage.OFFICE, discrete_needs=["video_editing"]), repo
        )
    finally:
        repo.close()
    assert not pool_plain.get(ComponentType.GPU)
    assert pool_dgpu.get(ComponentType.GPU)


# ---------------------------------------------------------------------------
# 3. Effective price (not seed_price_twd) is fed into scoring
# ---------------------------------------------------------------------------

def test_researcher_uses_effective_price_over_seed(tmp_path):
    """If a fresh coolpc price exists, the Researcher should score against it
    rather than against components.seed_price_twd."""
    repo = _seeded_repo(tmp_path)
    try:
        # Pick a known CPU and seed a *different* fresh coolpc price for it.
        target_id = "cpu_amd_ryzen_5_7500f"
        comp = repo.get_component_by_id(target_id)
        assert comp is not None
        assert comp.seed_price_twd == 5500

        now = datetime.now(timezone.utc)
        fresh_price = 4000  # well below seed
        repo.upsert_component_price(
            PriceRecord(
                id=make_price_record_id("coolpc", target_id, "Test"),
                component_id=target_id,
                source="coolpc",
                source_product_name="Test",
                price_twd=fresh_price,
                available_status="available",
                fetched_at=now - timedelta(hours=1),
            )
        )

        pool = research(_req(Usage.GAMING, budget=50000), repo)
    finally:
        repo.close()

    cpu_scored = next(
        (sc for sc in pool[ComponentType.CPU] if sc.component.id == target_id),
        None,
    )
    assert cpu_scored is not None

    # Independently re-score with each price to verify the Researcher used the
    # fresh one (lower price ⇒ better value_score).
    from pc_agent.scoring import aggregate_score
    from pc_agent.profiles import (
        category_target_twd,
        determine_gpu_mode,
        get_budget_profile,
    )

    req = _req(Usage.GAMING, budget=50000)
    profile = get_budget_profile(req.usage, determine_gpu_mode(req))
    target = category_target_twd(req.budget_twd, profile, ComponentType.CPU)

    fresh_scored = aggregate_score(
        component=comp,
        requirement=req,
        forum_score_obj=None,
        target_budget_twd=target,
        price_override_twd=fresh_price,
    )
    seed_scored = aggregate_score(
        component=comp,
        requirement=req,
        forum_score_obj=None,
        target_budget_twd=target,
        price_override_twd=comp.seed_price_twd,
    )
    assert fresh_scored.value_score > seed_scored.value_score
    # Researcher's total should be (very nearly) equal to the fresh-price-derived total.
    assert abs(cpu_scored.total_score - fresh_scored.total_score) < 1e-9


# ---------------------------------------------------------------------------
# Researcher has no forbidden dependencies
# ---------------------------------------------------------------------------

def test_researcher_has_no_forbidden_imports():
    """Researcher specifically must not depend on Builder or LLM (UserProxy
    legitimately uses LLM and is tested separately)."""
    forbidden = (
        "pc_agent.builder",
        "pc_agent.llm",
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.background",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
    )
    researcher_path = Path(agents_pkg.__file__).parent / "researcher.py"
    text = researcher_path.read_text(encoding="utf-8")
    offenders: list[str] = []
    for needle in forbidden:
        if f"import {needle}" in text or f"from {needle}" in text:
            offenders.append(f"researcher.py imports forbidden {needle!r}")
    assert not offenders, offenders
