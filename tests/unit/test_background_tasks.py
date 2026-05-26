"""Unit tests for the background task interface.

All tests use a monkey-patched `update_forum_data` so they never touch
PTT or the network. The CLI script test loads the file via importlib
and dispatches through the same fake.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import pc_agent.background as background_pkg
import pc_agent.cli as cli_pkg
import pc_agent.orchestrator as orchestrator_pkg
from pc_agent.background import (
    BackgroundTask,
    CronRunner,
    ForumUpdateTask,
    TaskReport,
)
from pc_agent.background.task import _TaskOutcome
from pc_agent.db import Repository, seed_db
from pc_agent.forum_pipeline import PipelineReport


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded_db(tmp_path) -> Path:
    db = tmp_path / "bg.db"
    seed_db(db)
    return db


def _fake_pipeline_report(
    *,
    errors=None,
    dry_run: bool = False,
    fetched: int = 2,
    stored: int = 2,
    parsed: int = 1,
    forum_scores: int = 1,
) -> PipelineReport:
    return PipelineReport(
        fetched_article_count=fetched,
        stored_post_count=stored,
        stored_comment_count=stored,
        parsed_build_count=parsed,
        no_build_count=0,
        failed_count=0,
        forum_score_updated_count=forum_scores,
        skipped_count=0,
        errors=list(errors or []),
        dry_run=dry_run,
    )


# ---------------------------------------------------------------------------
# 1. TaskReport serialisation
# ---------------------------------------------------------------------------

def test_task_report_roundtrips_through_json():
    original = TaskReport(
        task_name="forum-update",
        started_at=datetime(2026, 5, 24, 3, 0, tzinfo=timezone.utc),
        finished_at=datetime(2026, 5, 24, 3, 0, 12, tzinfo=timezone.utc),
        success=True,
        message="ok",
        details_json='{"fetched": 5, "stored": 5}',
        errors=[],
    )
    restored = TaskReport.model_validate_json(original.model_dump_json())
    assert restored == original
    # The serialised form is plain JSON usable by Hermes / cron consumers.
    payload = json.loads(original.model_dump_json())
    assert payload["task_name"] == "forum-update"
    assert payload["success"] is True


def test_task_report_failure_with_errors_roundtrips():
    rep = TaskReport(
        task_name="forum-update",
        started_at=datetime(2026, 5, 24, 3, 0, tzinfo=timezone.utc),
        finished_at=datetime(2026, 5, 24, 3, 0, 5, tzinfo=timezone.utc),
        success=False,
        message="network unreachable",
        errors=["list_recent_articles failed: connection reset"],
    )
    assert TaskReport.model_validate_json(rep.model_dump_json()) == rep


# ---------------------------------------------------------------------------
# 2. ForumUpdateTask success path
# ---------------------------------------------------------------------------

def test_forum_update_task_success_when_pipeline_has_no_errors(
    seeded_db, monkeypatch
):
    from pc_agent.background import jobs as jobs_mod

    def fake_update(repo, **kwargs):
        return _fake_pipeline_report(errors=[])

    monkeypatch.setattr(jobs_mod, "update_forum_data", fake_update)

    task = ForumUpdateTask(db_path=seeded_db, pages=1)
    report = task.run()

    assert report.task_name == "forum-update"
    assert report.success is True
    assert report.errors == []
    # details_json carries the PipelineReport as a JSON string.
    details = json.loads(report.details_json)
    assert details["fetched_article_count"] == 2
    assert details["dry_run"] is False
    # started_at <= finished_at; both have UTC tzinfo.
    assert report.started_at <= report.finished_at
    assert report.started_at.tzinfo is not None


# ---------------------------------------------------------------------------
# 3. ForumUpdateTask failure path
# ---------------------------------------------------------------------------

def test_forum_update_task_failure_when_pipeline_has_errors(
    seeded_db, monkeypatch
):
    from pc_agent.background import jobs as jobs_mod

    def fake_update(repo, **kwargs):
        return _fake_pipeline_report(
            errors=["list_recent_articles failed: simulated outage"],
        )

    monkeypatch.setattr(jobs_mod, "update_forum_data", fake_update)

    task = ForumUpdateTask(db_path=seeded_db, pages=1)
    report = task.run()

    assert report.success is False
    assert any("simulated outage" in e for e in report.errors)


# ---------------------------------------------------------------------------
# 4. dry_run is plumbed through to update_forum_data
# ---------------------------------------------------------------------------

def test_forum_update_task_propagates_dry_run(seeded_db, monkeypatch):
    from pc_agent.background import jobs as jobs_mod

    captured: dict = {}

    def fake_update(repo, **kwargs):
        captured.update(kwargs)
        return _fake_pipeline_report(dry_run=kwargs.get("dry_run", False))

    monkeypatch.setattr(jobs_mod, "update_forum_data", fake_update)

    task = ForumUpdateTask(db_path=seeded_db, pages=1, dry_run=True)
    report = task.run()

    assert captured["dry_run"] is True
    assert captured["pages"] == 1
    assert report.success is True


# ---------------------------------------------------------------------------
# 5. pages out of [1, 5] → clean failure (not a crash)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad_pages", [0, 6, 10, -1])
def test_forum_update_task_rejects_out_of_range_pages(seeded_db, bad_pages):
    task = ForumUpdateTask(db_path=seeded_db, pages=bad_pages)
    report = task.run()
    assert report.success is False
    assert "pages" in report.message.lower()
    assert any("pages_out_of_range" in e for e in report.errors)


# ---------------------------------------------------------------------------
# Crash protection — base class converts any exception into a TaskReport
# ---------------------------------------------------------------------------

class _ExplodingTask(BackgroundTask):
    @property
    def task_name(self) -> str:
        return "exploder"

    def _execute(self) -> _TaskOutcome:
        raise RuntimeError("boom")


def test_background_task_run_never_propagates_exceptions():
    report = _ExplodingTask().run()
    assert report.success is False
    assert report.task_name == "exploder"
    assert any("boom" in e for e in report.errors)
    assert "boom" in report.message


def test_background_task_is_abstract():
    with pytest.raises(TypeError):
        BackgroundTask()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# CronRunner
# ---------------------------------------------------------------------------

class _NoopTask(BackgroundTask):
    @property
    def task_name(self) -> str:
        return "noop"

    def _execute(self) -> _TaskOutcome:
        return _TaskOutcome(success=True, message="ok")


def test_cron_runner_register_and_run():
    runner = CronRunner()
    runner.register(_NoopTask())
    assert runner.list_tasks() == ["noop"]
    assert runner.has_task("noop")
    report = runner.run("noop")
    assert report.success is True
    assert report.task_name == "noop"


def test_cron_runner_rejects_duplicate_registration():
    runner = CronRunner()
    runner.register(_NoopTask())
    with pytest.raises(ValueError):
        runner.register(_NoopTask())


def test_cron_runner_unknown_task_raises_key_error():
    runner = CronRunner()
    with pytest.raises(KeyError):
        runner.run("does-not-exist")


# ---------------------------------------------------------------------------
# 6. scripts/run_background_job.py callable with monkey-patched pipeline
# ---------------------------------------------------------------------------

def _load_script_module():
    script_path = (
        Path(__file__).resolve().parent.parent.parent
        / "scripts"
        / "run_background_job.py"
    )
    spec = importlib.util.spec_from_file_location("rbj_script", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_main_invokes_forum_update_with_fake_pipeline(
    seeded_db, monkeypatch, capsys
):
    from pc_agent.background import jobs as jobs_mod

    captured: dict = {}

    def fake_update(repo, **kwargs):
        captured.update(kwargs)
        return _fake_pipeline_report(dry_run=kwargs.get("dry_run", False))

    monkeypatch.setattr(jobs_mod, "update_forum_data", fake_update)
    script = _load_script_module()

    rc = script.main(
        ["forum-update", "--db", str(seeded_db), "--pages", "1", "--dry-run"]
    )
    assert rc == 0
    assert captured["dry_run"] is True
    assert captured["pages"] == 1

    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["task_name"] == "forum-update"
    assert payload["success"] is True


def test_script_main_returns_nonzero_when_task_has_errors(
    seeded_db, monkeypatch
):
    from pc_agent.background import jobs as jobs_mod

    monkeypatch.setattr(
        jobs_mod,
        "update_forum_data",
        lambda repo, **kw: _fake_pipeline_report(errors=["boom"]),
    )
    script = _load_script_module()

    rc = script.main(["forum-update", "--db", str(seeded_db), "--pages", "1"])
    assert rc == 1


# ---------------------------------------------------------------------------
# 7. Background module has no forbidden imports
# ---------------------------------------------------------------------------

def test_background_module_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.builder",
        "pc_agent.scoring",
        "pc_agent.compatibility",
        "pc_agent.llm",
        "openai",
        "anthropic",
        "hermes",
        "gx10",
    )
    pkg_dir = Path(background_pkg.__file__).parent
    offenders: list[str] = []
    for f in pkg_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# 8. Orchestrator / CLI recommend path does NOT import background
# ---------------------------------------------------------------------------

def test_orchestrator_does_not_import_background():
    orchestrator_dir = Path(orchestrator_pkg.__file__).parent
    for f in orchestrator_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "pc_agent.background" not in text, (
            f"{f.name} must not import pc_agent.background"
        )


def test_cli_recommend_does_not_import_background():
    cli_dir = Path(cli_pkg.__file__).parent
    for f in cli_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "pc_agent.background" not in text, (
            f"{f.name} must not import pc_agent.background"
        )


def test_agents_do_not_import_background():
    import pc_agent.agents as agents_pkg
    agents_dir = Path(agents_pkg.__file__).parent
    for f in agents_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "pc_agent.background" not in text, (
            f"{f.name} must not import pc_agent.background"
        )


# ---------------------------------------------------------------------------
# 9. Hermes integration doc exists and locks the contract
# ---------------------------------------------------------------------------

def test_hermes_integration_doc_exists_and_states_non_decision_role():
    doc = (
        Path(__file__).resolve().parent.parent.parent
        / "docs"
        / "hermes_integration.md"
    )
    assert doc.exists(), "docs/hermes_integration.md must exist"
    text = doc.read_text(encoding="utf-8")
    # The doc must clearly state Hermes is not a decision maker.
    lowered = text.lower()
    assert "does not make final recommendation decisions" in lowered or (
        "不負責" in text and ("最終" in text or "final" in lowered)
    )
    # It must list the actual command surface, not just hand-wave.
    assert "scripts/run_background_job.py" in text
    assert "forum-update" in text
    # And explicitly call out non-responsibilities.
    for forbidden in ("builder", "compatibility", "scoring"):
        assert forbidden in lowered, (
            f"hermes_integration.md must explicitly mention "
            f"{forbidden!r} as a non-responsibility"
        )
