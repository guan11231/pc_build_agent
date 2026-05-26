"""End-to-end orchestrator + CLI tests.

These exercise the full pipeline against a temp DB seeded from
data/seed_components.yaml: Researcher → Builder → Compatibility → Explainer,
and the Typer CLI surface around it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import pc_agent.agents as agents_pkg
import pc_agent.orchestrator as orchestrator_pkg
from pc_agent.cli.main import app
from pc_agent.db import Repository, seed_db
from pc_agent.models.enums import (
    BudgetRangeFlag,
    BudgetWarning,
    ComponentType,
    GpuMode,
)
from pc_agent.models.requirement import UserRequirement
from pc_agent.orchestrator import (
    BUDGET_HARD_CEILING,
    BUDGET_HARD_FLOOR,
    OrchestratorError,
    check_budget_range,
    recommend,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded_db_path(tmp_path) -> Path:
    db = tmp_path / "e2e.db"
    seed_db(db)
    return db


@pytest.fixture()
def seeded_repo(seeded_db_path) -> Repository:
    r = Repository(seeded_db_path)
    yield r
    r.close()


def _gaming(budget=50_000) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget,
        usage="gaming",  # type: ignore[arg-type]
        raw_input=f"{budget} gaming",
    )


def _office(budget=30_000, discrete_needs=None) -> UserRequirement:
    return UserRequirement(
        budget_twd=budget,
        usage="office",  # type: ignore[arg-type]
        discrete_gpu_needs=discrete_needs or [],
        raw_input=f"{budget} office",
    )


# ---------------------------------------------------------------------------
# Budget-range gate
# ---------------------------------------------------------------------------

def test_budget_range_flags():
    assert check_budget_range(10_000) is BudgetRangeFlag.REJECTED_LOW
    assert check_budget_range(BUDGET_HARD_FLOOR) is BudgetRangeFlag.SUBOPTIMAL_LOW
    assert check_budget_range(19_999) is BudgetRangeFlag.SUBOPTIMAL_LOW
    assert check_budget_range(20_000) is BudgetRangeFlag.OPTIMAL
    assert check_budget_range(60_000) is BudgetRangeFlag.OPTIMAL
    assert check_budget_range(60_001) is BudgetRangeFlag.SUBOPTIMAL_HIGH
    assert check_budget_range(BUDGET_HARD_CEILING) is BudgetRangeFlag.SUBOPTIMAL_HIGH
    assert check_budget_range(200_000) is BudgetRangeFlag.REJECTED_HIGH


def test_orchestrator_rejects_under_floor(seeded_repo):
    with pytest.raises(OrchestratorError) as exc:
        recommend(UserRequirement(budget_twd=10_000, usage="gaming", raw_input="x"), seeded_repo)  # type: ignore[arg-type]
    assert "minimum" in str(exc.value).lower() or "below" in str(exc.value).lower()


def test_orchestrator_rejects_over_ceiling(seeded_repo):
    with pytest.raises(OrchestratorError) as exc:
        recommend(UserRequirement(budget_twd=200_000, usage="gaming", raw_input="x"), seeded_repo)  # type: ignore[arg-type]
    assert "maximum" in str(exc.value).lower() or "exceed" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Orchestrator happy paths
# ---------------------------------------------------------------------------

def test_orchestrator_produces_valid_gaming_report(seeded_repo):
    report = recommend(_gaming(50_000), seeded_repo)
    b = report.build
    assert b.gpu_mode is GpuMode.DISCRETE
    assert b.items[ComponentType.GPU] is not None
    assert b.items[ComponentType.CPU] is not None
    assert b.total_price_twd <= 50_000
    assert report.compatibility.has_critical_error is False
    # Explainer should have populated something for every selected component.
    for ct, comp in b.items.items():
        if comp is not None or ct in {ComponentType.GPU, ComponentType.COOLER}:
            assert ct in report.per_item_explanation
    # Gaming upgrade pass should have either pushed utilisation past 0.85
    # or left a note saying it couldn't.
    if b.budget_utilization < 0.85:
        assert b.upgrade_notes, "gaming low-util builds must come back with a note"


def test_orchestrator_gaming_upgrade_pass_improves_utilisation(seeded_repo):
    """With the current seed pool, gaming 50k should reach >= 0.85
    utilisation thanks to the upgrade pass."""
    report = recommend(_gaming(50_000), seeded_repo)
    assert report.build.budget_utilization >= 0.85
    assert report.build.upgrade_notes
    # At least one note must describe an upgrade swap.
    assert any(n.lower().startswith("upgraded") for n in report.build.upgrade_notes)


def test_cli_recommend_default_does_not_use_llm(seeded_db_path, monkeypatch):
    """Default CLI invocation must never call the LLM hook — guards against
    accidentally requiring env vars or making demos break offline."""
    from pc_agent.cli import main as cli_main

    def _explode():  # pragma: no cover — must never be called
        raise AssertionError("LLM factory must not be called without --llm-explainer")

    monkeypatch.setattr(cli_main, "_make_llm_client", _explode)
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        ["recommend", "--db", str(seeded_db_path), "--requirement-json", payload],
    )
    assert result.exit_code == 0, result.output


def test_cli_recommend_with_llm_explainer_uses_llm(seeded_db_path, monkeypatch):
    from pc_agent.cli import main as cli_main
    from pc_agent.llm import FakeLLMClient

    marker = "這是一台值得入手的 50K 遊戲機，重點放在 GPU 與 CPU 平衡。"
    fake = FakeLLMClient(canned_text=marker)
    monkeypatch.setattr(cli_main, "_make_llm_client", lambda: fake)

    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-json", payload,
            "--llm-explainer",
        ],
    )
    assert result.exit_code == 0, result.output
    assert marker in result.stdout


def test_cli_recommend_llm_explainer_falls_back_when_client_construction_fails(
    seeded_db_path, monkeypatch
):
    from pc_agent.cli import main as cli_main

    def _fail():
        raise RuntimeError("env not configured")

    monkeypatch.setattr(cli_main, "_make_llm_client", _fail)
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-json", payload,
            "--llm-explainer",
        ],
    )
    assert result.exit_code == 0, result.output
    combined = result.output + (result.stderr or "")
    assert "warning" in combined.lower()
    assert "rule-based" in combined.lower() or "fallback" in combined.lower()
    # Even with the warning, the actual recommendation is rendered.
    assert "Total:" in result.stdout


def test_cli_recommend_llm_explainer_falls_back_when_call_fails(
    seeded_db_path, monkeypatch
):
    from pc_agent.cli import main as cli_main
    from pc_agent.llm import LLMError

    class _FailingClient:
        @property
        def provider_name(self): return "failing"
        def generate_text(self, prompt):
            raise LLMError("simulated outage")
        def generate_json(self, prompt, schema_name=None):
            raise LLMError("simulated outage")

    monkeypatch.setattr(cli_main, "_make_llm_client", lambda: _FailingClient())
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-json", payload,
            "--llm-explainer",
        ],
    )
    assert result.exit_code == 0, result.output
    combined = result.output + (result.stderr or "")
    assert "rule-based" in combined.lower() or "fallback" in combined.lower()
    assert "Total:" in result.stdout


def test_cli_recommend_shows_upgrade_notes_in_output(seeded_db_path):
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        ["recommend", "--db", str(seeded_db_path), "--requirement-json", payload],
    )
    assert result.exit_code == 0, result.output
    assert "Upgrade pass:" in result.stdout
    assert "upgraded gpu" in result.stdout.lower()


def test_orchestrator_produces_valid_office_igpu_report(seeded_repo):
    report = recommend(_office(30_000), seeded_repo)
    b = report.build
    assert b.gpu_mode is GpuMode.INTEGRATED
    assert b.items[ComponentType.GPU] is None
    cpu = b.items[ComponentType.CPU]
    assert cpu is not None and cpu.spec.has_igpu is True  # type: ignore[union-attr]
    assert b.total_price_twd <= 30_000
    # Office often under-utilises — accept either NONE or LOW_UTILIZATION.
    assert b.budget_warning in (BudgetWarning.NONE, BudgetWarning.LOW_UTILIZATION)
    assert report.compatibility.has_critical_error is False


def test_orchestrator_seed_price_disclaimer_appears_in_text():
    """When prices come from seed_price_twd the explainer must include the
    'sample seed price' disclaimer so users aren't misled."""
    from pc_agent.agents.explainer import render_text
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        db_path = Path(d) / "x.db"
        seed_db(db_path)
        repo = Repository(db_path)
        try:
            report = recommend(_gaming(50_000), repo)
        finally:
            repo.close()
    text = render_text(report)
    assert "sample seed price" in text


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def test_cli_recommend_with_inline_json(seeded_db_path):
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        ["recommend", "--db", str(seeded_db_path), "--requirement-json", payload],
    )
    assert result.exit_code == 0, result.output
    assert "PC Builder Recommendation" in result.stdout
    assert "Total:" in result.stdout
    assert "gpu_mode: discrete" in result.stdout


def test_cli_recommend_with_requirement_file(seeded_db_path, tmp_path):
    req_path = tmp_path / "req.json"
    req_path.write_text(json.dumps(
        {"budget_twd": 30_000, "usage": "office", "raw_input": "office"}
    ))
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-file", str(req_path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "gpu_mode: integrated" in result.stdout


def test_cli_recommend_with_packaged_example_file(seeded_db_path):
    # Use the example shipped under examples/requirements/.
    example = (
        Path(__file__).resolve().parent.parent.parent
        / "examples" / "requirements" / "gaming_50k.json"
    )
    assert example.exists()
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-file", str(example),
        ],
    )
    assert result.exit_code == 0, result.output


def test_cli_recommend_rejects_too_low_budget(seeded_db_path):
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 10_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        ["recommend", "--db", str(seeded_db_path), "--requirement-json", payload],
    )
    assert result.exit_code != 0
    # stderr is merged into output by CliRunner default.
    combined = result.output + (result.stderr or "")
    assert "below" in combined.lower() or "minimum" in combined.lower()


def test_cli_recommend_rejects_too_high_budget(seeded_db_path):
    runner = CliRunner()
    payload = json.dumps({"budget_twd": 200_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        ["recommend", "--db", str(seeded_db_path), "--requirement-json", payload],
    )
    assert result.exit_code != 0
    combined = result.output + (result.stderr or "")
    assert "exceed" in combined.lower() or "maximum" in combined.lower()


def test_cli_recommend_handles_builder_failure_cleanly(seeded_db_path):
    """If Builder cannot produce a build (here: empty DB), the CLI should
    surface a readable error and a non-zero exit — never a traceback."""
    # Wipe components/prices so Researcher returns an empty pool.
    empty_db = seeded_db_path.parent / "empty.db"
    # Initialise a fresh empty DB without seeding.
    from pc_agent.db import Repository as Repo
    r = Repo(empty_db)
    r.initialize()
    r.close()

    runner = CliRunner()
    payload = json.dumps({"budget_twd": 50_000, "usage": "gaming", "raw_input": "x"})
    result = runner.invoke(
        app,
        ["recommend", "--db", str(empty_db), "--requirement-json", payload],
    )
    assert result.exit_code != 0
    combined = result.output + (result.stderr or "")
    assert "Recommendation failed" in combined or "Builder" in combined


def test_cli_recommend_requires_one_input_source(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(app, ["recommend", "--db", str(seeded_db_path)])
    assert result.exit_code != 0


def test_cli_recommend_with_natural_language_text(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-text", "預算 50000，主要玩 2K 遊戲，希望安靜一點",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "gpu_mode: discrete" in result.stdout
    assert "Total:" in result.stdout


def test_cli_recommend_with_natural_language_office(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-text", "三萬 辦公 文書機",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "gpu_mode: integrated" in result.stdout


def test_cli_recommend_text_with_unparseable_input_fails_cleanly(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-text", "嗨你好",  # no budget, no usage
        ],
    )
    assert result.exit_code != 0
    combined = result.output + (result.stderr or "")
    assert "Cannot interpret" in combined or "budget" in combined.lower()


def test_cli_recommend_rejects_two_sources_json_and_text(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-json", '{"budget_twd":50000,"usage":"gaming","raw_input":"x"}',
            "--requirement-text", "預算 50000 gaming",
        ],
    )
    assert result.exit_code != 0
    combined = result.output + (result.stderr or "")
    assert "only one" in combined.lower() or "one of" in combined.lower()


def test_cli_recommend_emits_peripherals_warning(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-text", "預算 50000，主要玩遊戲，含螢幕",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "peripherals are not included" in result.stdout


def test_cli_recommend_no_peripherals_warning_when_not_requested(seeded_db_path):
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-text", "預算 50000，主要玩遊戲，只要主機",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "peripherals are not included" not in result.stdout


def test_cli_recommend_rejects_two_sources_file_and_text(seeded_db_path, tmp_path):
    req = tmp_path / "r.json"
    req.write_text('{"budget_twd":50000,"usage":"gaming","raw_input":"x"}')
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "recommend",
            "--db", str(seeded_db_path),
            "--requirement-file", str(req),
            "--requirement-text", "預算 50000 gaming",
        ],
    )
    assert result.exit_code != 0


def test_cli_version_still_works():
    runner = CliRunner()
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.stdout


# ---------------------------------------------------------------------------
# No forbidden imports in agents + orchestrator
# ---------------------------------------------------------------------------

def test_agents_and_orchestrator_have_no_forbidden_imports():
    """Researcher / rule-based Explainer must remain LLM-free.
    UserProxy and llm_explainer legitimately use pc_agent.llm and are
    checked separately. Orchestrator may type-annotate against
    LLMClient — it dispatches but does not itself perform LLM calls."""

    # 1. Researcher and rule-based explainer: zero tolerance for LLM imports.
    strict_forbidden = (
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
    agents_dir = Path(agents_pkg.__file__).parent
    strict_files = [agents_dir / "researcher.py", agents_dir / "explainer.py"]

    # 2. Orchestrator: may type-hint against LLMClient, but no provider SDKs
    # or network libraries, and definitely no crawler/parser/forum modules.
    relaxed_forbidden = (
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.background",
        "pc_agent.forum_pipeline",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
    )
    orchestrator_files = list(Path(orchestrator_pkg.__file__).parent.glob("*.py"))

    offenders: list[str] = []
    for f in strict_files:
        text = f.read_text(encoding="utf-8")
        for needle in strict_forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    for f in orchestrator_files:
        text = f.read_text(encoding="utf-8")
        for needle in relaxed_forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
