"""Exit-code contract for the three background-job CLI scripts.

This file is the single, discoverable place that documents what each
script returns. The contract is uniform:

    exit 0 — pipeline / task ran AND `errors` is empty (or `success=True`
             for `BackgroundTask` runs)
    exit 1 — pipeline / task ran but reported errors (or `success=False`)
    exit 2 — bad CLI invocation (argparse failure, pages out of range)

`dry-run` controls whether the DB gets written; it does NOT control
network access. Only `scripts/run_mvp_demo.py` is guaranteed offline.

These tests use monkey-patches everywhere so nothing touches the real
PTT or CoolPC servers.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pc_agent.db import seed_db
from pc_agent.forum_pipeline import PipelineReport
from pc_agent.pricing import (
    CoolPCPriceProvider,
    FetchedProduct,
    PriceProviderError,
    PriceUpdateReport,
)


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO_ROOT / "scripts"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_script(filename: str):
    path = SCRIPTS / filename
    spec = importlib.util.spec_from_file_location(filename, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def seeded_db(tmp_path) -> Path:
    db = tmp_path / "ec.db"
    seed_db(db)
    return db


def _ok_pipeline_report(dry_run: bool = False) -> PipelineReport:
    return PipelineReport(
        fetched_article_count=1, stored_post_count=1, stored_comment_count=2,
        parsed_build_count=1, no_build_count=0, failed_count=0,
        forum_score_updated_count=1, skipped_count=0, errors=[],
        dry_run=dry_run,
    )


def _err_pipeline_report(dry_run: bool = False) -> PipelineReport:
    return PipelineReport(
        fetched_article_count=0, stored_post_count=0, stored_comment_count=0,
        parsed_build_count=0, no_build_count=0, failed_count=1,
        forum_score_updated_count=0, skipped_count=0,
        errors=["simulated fetch failure"],
        dry_run=dry_run,
    )


# ---------------------------------------------------------------------------
# scripts/update_forum_data.py
# ---------------------------------------------------------------------------

class TestUpdateForumDataExitCodes:

    def test_success_returns_zero(self, seeded_db, monkeypatch):
        script = _load_script("update_forum_data.py")
        monkeypatch.setattr(
            script, "update_forum_data",
            lambda repo, **kw: _ok_pipeline_report(dry_run=kw.get("dry_run", False)),
        )
        rc = script.main(["--db", str(seeded_db), "--pages", "1", "--dry-run"])
        assert rc == 0

    def test_pipeline_errors_return_one(self, seeded_db, monkeypatch):
        """Errors in the PipelineReport must surface as exit 1 so
        cron / Hermes can alert."""
        script = _load_script("update_forum_data.py")
        monkeypatch.setattr(
            script, "update_forum_data",
            lambda repo, **kw: _err_pipeline_report(dry_run=kw.get("dry_run", False)),
        )
        rc = script.main(["--db", str(seeded_db), "--pages", "1", "--dry-run"])
        assert rc == 1

    def test_pages_out_of_range_returns_two(self, seeded_db):
        """Pages > MAX is a CLI misuse — exit 2, not 1."""
        script = _load_script("update_forum_data.py")
        rc = script.main(["--db", str(seeded_db), "--pages", "99"])
        assert rc == 2

    def test_dry_run_with_errors_still_returns_one(self, seeded_db, monkeypatch):
        """dry-run only controls DB writes, not the exit-code contract."""
        script = _load_script("update_forum_data.py")
        monkeypatch.setattr(
            script, "update_forum_data",
            lambda repo, **kw: _err_pipeline_report(dry_run=True),
        )
        rc = script.main(["--db", str(seeded_db), "--pages", "1", "--dry-run"])
        assert rc == 1


# ---------------------------------------------------------------------------
# scripts/update_prices.py
# ---------------------------------------------------------------------------

class TestUpdatePricesExitCodes:

    def _patch_provider(self, monkeypatch, script, fetcher):
        real_cls = script.CoolPCPriceProvider
        monkeypatch.setattr(
            script, "CoolPCPriceProvider",
            lambda *a, **kw: real_cls(fetcher=fetcher, rate_limit_seconds=0),
        )

    def test_success_returns_zero(self, seeded_db, monkeypatch):
        script = _load_script("update_prices.py")
        self._patch_provider(
            monkeypatch, script,
            lambda _url: "AMD Ryzen 5 7500F 六核心處理器, $5,490\n",
        )
        rc = script.main(["--db", str(seeded_db), "--dry-run"])
        assert rc == 0

    def test_provider_error_returns_one(self, seeded_db, monkeypatch):
        """A network outage should produce PriceProviderError; pipeline
        catches it and counts it as an error → exit 1."""
        script = _load_script("update_prices.py")

        def boom(_url):
            raise PriceProviderError("simulated outage")

        self._patch_provider(monkeypatch, script, boom)
        rc = script.main(["--db", str(seeded_db), "--dry-run"])
        assert rc == 1

    def test_unknown_component_id_returns_one(self, seeded_db, monkeypatch):
        """An invalid --component-id lands in PriceUpdateReport.errors,
        which must surface as exit 1."""
        script = _load_script("update_prices.py")
        self._patch_provider(monkeypatch, script, lambda _url: "")
        rc = script.main([
            "--db", str(seeded_db),
            "--component-id", "this_component_does_not_exist",
            "--dry-run",
        ])
        assert rc == 1

    def test_missing_db_arg_returns_two(self):
        """argparse exits 2 on missing required args (Python's default
        for `parser.error()`)."""
        script = _load_script("update_prices.py")
        with pytest.raises(SystemExit) as exc:
            script.main([])
        assert exc.value.code == 2

    def test_dry_run_does_not_write_to_db(self, seeded_db, monkeypatch):
        """Even with a successful run, dry-run must not upsert
        component_prices rows."""
        from pc_agent.db import Repository

        script = _load_script("update_prices.py")
        self._patch_provider(
            monkeypatch, script,
            lambda _url: "AMD Ryzen 5 7500F 六核心處理器, $5,490\n",
        )
        rc = script.main(["--db", str(seeded_db), "--dry-run"])
        assert rc == 0

        repo = Repository(seeded_db)
        try:
            for comp in repo.list_components():
                rows = repo.list_prices_for_component(comp.id)
                assert all(r.source != "coolpc" for r in rows), (
                    f"dry-run unexpectedly wrote a coolpc row for {comp.id}"
                )
        finally:
            repo.close()


# ---------------------------------------------------------------------------
# scripts/run_background_job.py
# ---------------------------------------------------------------------------

class TestRunBackgroundJobExitCodes:

    def test_forum_update_success_returns_zero(self, seeded_db, monkeypatch):
        from pc_agent.background import jobs as jobs_mod

        monkeypatch.setattr(
            jobs_mod, "update_forum_data",
            lambda repo, **kw: _ok_pipeline_report(dry_run=kw.get("dry_run", False)),
        )
        script = _load_script("run_background_job.py")
        rc = script.main(
            ["forum-update", "--db", str(seeded_db), "--pages", "1", "--dry-run"]
        )
        assert rc == 0

    def test_forum_update_errors_return_one(self, seeded_db, monkeypatch):
        from pc_agent.background import jobs as jobs_mod

        monkeypatch.setattr(
            jobs_mod, "update_forum_data",
            lambda repo, **kw: _err_pipeline_report(dry_run=kw.get("dry_run", False)),
        )
        script = _load_script("run_background_job.py")
        rc = script.main(
            ["forum-update", "--db", str(seeded_db), "--pages", "1", "--dry-run"]
        )
        assert rc == 1

    def test_price_update_success_returns_zero(self, seeded_db, monkeypatch):
        from pc_agent.background import jobs as jobs_mod
        real_cls = jobs_mod.CoolPCPriceProvider
        monkeypatch.setattr(
            jobs_mod, "CoolPCPriceProvider",
            lambda *a, **kw: real_cls(
                fetcher=lambda _u: "AMD Ryzen 5 7500F, $5,490\n",
                rate_limit_seconds=0,
            ),
        )
        script = _load_script("run_background_job.py")
        rc = script.main(["price-update", "--db", str(seeded_db), "--dry-run"])
        assert rc == 0

    def test_price_update_provider_error_returns_one(self, seeded_db, monkeypatch):
        """price-update wraps in BackgroundTask; provider outage →
        TaskReport.success=False → exit 1."""
        from pc_agent.background import jobs as jobs_mod
        real_cls = jobs_mod.CoolPCPriceProvider

        def boom(_url):
            raise PriceProviderError("simulated outage")

        monkeypatch.setattr(
            jobs_mod, "CoolPCPriceProvider",
            lambda *a, **kw: real_cls(fetcher=boom, rate_limit_seconds=0),
        )
        script = _load_script("run_background_job.py")
        rc = script.main(["price-update", "--db", str(seeded_db), "--dry-run"])
        assert rc == 1

    def test_missing_subcommand_returns_two(self):
        script = _load_script("run_background_job.py")
        with pytest.raises(SystemExit) as exc:
            script.main([])
        assert exc.value.code == 2

    def test_unknown_subcommand_returns_two(self):
        script = _load_script("run_background_job.py")
        with pytest.raises(SystemExit) as exc:
            script.main(["bogus-task", "--db", "/tmp/_x.db"])
        assert exc.value.code == 2


# ---------------------------------------------------------------------------
# scripts/run_mvp_demo.py — the offline guarantee
# ---------------------------------------------------------------------------

def test_mvp_demo_returns_zero_and_does_not_use_network(tmp_path, monkeypatch):
    """The MVP demo is the only script in this group with an offline
    guarantee. Block urllib + sockets and confirm it still exits 0."""
    import socket as _socket
    import urllib.request

    def _blocked_urlopen(*a, **kw):
        raise AssertionError(
            "MVP demo must not perform real HTTP — got urlopen call"
        )

    def _blocked_connect(self, address):
        raise AssertionError(
            f"MVP demo must not open sockets — got {address}"
        )

    monkeypatch.setattr(urllib.request, "urlopen", _blocked_urlopen)
    monkeypatch.setattr(_socket.socket, "connect", _blocked_connect)

    script = _load_script("run_mvp_demo.py")
    rc = script.main([
        "--db", str(tmp_path / "demo.db"),
        "--output", str(tmp_path / "demo.json"),
        "--reset",
    ])
    assert rc == 0
