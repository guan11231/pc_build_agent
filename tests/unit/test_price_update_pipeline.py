"""Unit tests for the price update pipeline.

All tests inject a `CoolPCPriceProvider` with a fake fetcher — no real
HTTP traffic to coolpc.com.tw. The pipeline tests verify counts,
dry-run safety, error accumulation, and that updated prices flow
through `get_effective_price_for_component`.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

import pc_agent.background as background_pkg
import pc_agent.cli as cli_pkg
import pc_agent.orchestrator as orchestrator_pkg
from pc_agent.background import PriceUpdateTask
from pc_agent.db import Repository, seed_db
from pc_agent.pricing import (
    CoolPCPriceProvider,
    DummyPriceProvider,
    PriceProvider,
    PriceProviderError,
    PriceUpdateReport,
    update_component_prices,
)

NOW = datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc)

# A listing that lines up with the seed components from data/seed_components.yaml.
COOLPC_LISTING = """\
AMD Ryzen 5 7500F 六核心處理器, $4,590
Intel Core i5-14400F, 6,200
MSI MAG B650 Tomahawk WiFi, NT$4,290
GeForce RTX 4070, 18,500
Kingston FURY Beast 32GB (2x16GB) DDR5-6000, 3,150
"""


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded_repo(tmp_path):
    db = tmp_path / "p.db"
    seed_db(db)
    r = Repository(db)
    yield r
    r.close()


def _coolpc(text: str = COOLPC_LISTING) -> CoolPCPriceProvider:
    return CoolPCPriceProvider(fetcher=lambda url: text, rate_limit_seconds=0)


# ---------------------------------------------------------------------------
# Happy path: listings match seed components and prices are upserted
# ---------------------------------------------------------------------------

def test_update_writes_matching_prices_into_component_prices(seeded_repo):
    provider = _coolpc()
    report = update_component_prices(seeded_repo, provider)
    assert report.errors == []
    assert report.provider_name == "coolpc"
    assert report.components_processed == 42  # seed total
    assert report.matched_count >= 2          # at least the well-known parts
    assert report.upserted_count == report.matched_count
    # i5-14400F should now have a coolpc row.
    rows = seeded_repo.list_prices_for_component("cpu_intel_core_i5_14400f")
    sources = {r.source for r in rows}
    assert "coolpc" in sources


def test_effective_price_uses_coolpc_after_update(seeded_repo):
    provider = _coolpc()
    update_component_prices(seeded_repo, provider)
    eff = seeded_repo.get_effective_price_for_component(
        "cpu_intel_core_i5_14400f", now=NOW
    )
    assert eff is not None
    assert eff.source == "coolpc"
    assert eff.is_fresh is True
    assert eff.price_twd == 6200


# ---------------------------------------------------------------------------
# Unmatched listings are counted, not invented as components
# ---------------------------------------------------------------------------

def test_unmatched_listings_count_unmatched_and_do_not_invent_components(seeded_repo):
    listing = """\
AMD Ryzen 5 7500F 六核心處理器, $4,590
Some Unknown Chip Brand XYZ-9000, 5,000
"""
    provider = _coolpc(listing)
    report = update_component_prices(seeded_repo, provider)
    # 1 match (7500F), 41 unmatched (the other 41 seed components have no listing).
    assert report.matched_count == 1
    assert report.unmatched_count == 41
    # No new components were created.
    assert len(seeded_repo.list_components()) == 42


# ---------------------------------------------------------------------------
# dry_run path
# ---------------------------------------------------------------------------

def test_dry_run_does_not_touch_component_prices(seeded_repo):
    provider = _coolpc()
    report = update_component_prices(seeded_repo, provider, dry_run=True)
    assert report.dry_run is True
    assert report.matched_count >= 1
    # upserted_count is still reported (as if persisted) so operators see
    # what a real run would have written.
    assert report.upserted_count == report.matched_count
    # But the DB has zero coolpc rows.
    for comp in seeded_repo.list_components():
        rows = seeded_repo.list_prices_for_component(comp.id)
        assert all(r.source != "coolpc" for r in rows)


# ---------------------------------------------------------------------------
# Error accumulation: provider failure does not crash the pipeline
# ---------------------------------------------------------------------------

def test_provider_fetch_error_is_captured_not_crashed(seeded_repo):
    def boom(url):
        raise PriceProviderError("simulated outage")
    provider = CoolPCPriceProvider(fetcher=boom, rate_limit_seconds=0)
    report = update_component_prices(seeded_repo, provider)
    assert report.errors  # at least one error
    assert all("simulated outage" in e for e in report.errors[:1])
    # Nothing matched, nothing upserted.
    assert report.matched_count == 0
    assert report.upserted_count == 0


def test_unknown_component_ids_are_captured_in_errors(seeded_repo):
    provider = _coolpc()
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f", "made_up_id"]
    )
    assert any("made_up_id" in e for e in report.errors)
    # The valid id was still processed.
    assert report.components_processed == 1


# ---------------------------------------------------------------------------
# component_ids subset
# ---------------------------------------------------------------------------

def test_component_ids_restrict_scope(seeded_repo):
    provider = _coolpc()
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f"]
    )
    assert report.components_processed == 1
    assert report.matched_count == 1
    assert report.upserted_count == 1
    # Other seed components remain untouched.
    rows = seeded_repo.list_prices_for_component("cpu_intel_core_i5_14400f")
    assert all(r.source != "coolpc" for r in rows)


# ---------------------------------------------------------------------------
# DummyPriceProvider also works through the pipeline
# ---------------------------------------------------------------------------

def test_pipeline_works_with_dummy_provider(seeded_repo):
    provider: PriceProvider = DummyPriceProvider({
        "Ryzen 5 7500F": 5400,
        "RTX 4070": 18900,
    })
    report = update_component_prices(seeded_repo, provider)
    assert report.errors == []
    assert report.matched_count >= 1


# ---------------------------------------------------------------------------
# PriceUpdateTask wrapper
# ---------------------------------------------------------------------------

def test_price_update_task_success(tmp_path):
    db = tmp_path / "x.db"
    seed_db(db)
    task = PriceUpdateTask(db_path=db, provider=_coolpc())
    report = task.run()
    assert report.task_name == "price-update"
    assert report.success is True
    assert report.errors == []
    # The message is a human-readable summary.
    assert "provider=coolpc" in report.message
    assert "matched=" in report.message


def test_price_update_task_failure_when_provider_errors(tmp_path):
    db = tmp_path / "x.db"
    seed_db(db)
    def boom(url):
        raise PriceProviderError("nope")
    task = PriceUpdateTask(
        db_path=db,
        provider=CoolPCPriceProvider(fetcher=boom, rate_limit_seconds=0),
    )
    report = task.run()
    assert report.success is False
    assert report.errors


def test_price_update_task_dry_run_propagates(tmp_path):
    db = tmp_path / "x.db"
    seed_db(db)
    task = PriceUpdateTask(db_path=db, provider=_coolpc(), dry_run=True)
    report = task.run()
    assert report.success is True
    # Confirm DB is untouched.
    repo = Repository(db)
    try:
        for comp in repo.list_components():
            rows = repo.list_prices_for_component(comp.id)
            assert all(r.source != "coolpc" for r in rows)
    finally:
        repo.close()


# ---------------------------------------------------------------------------
# CLI: scripts/update_prices.py + scripts/run_background_job.py price-update
# ---------------------------------------------------------------------------

def _load_script(filename: str):
    path = (
        Path(__file__).resolve().parent.parent.parent / "scripts" / filename
    )
    spec = importlib.util.spec_from_file_location(filename, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_update_prices_script_main_runs_with_fake_fetcher(tmp_path, monkeypatch):
    """Patch CoolPCPriceProvider inside the script's module to use a fake
    fetcher, then invoke main()."""
    db = tmp_path / "x.db"
    seed_db(db)

    script = _load_script("update_prices.py")

    real_cls = script.CoolPCPriceProvider

    def _factory(*args, **kwargs):
        return real_cls(fetcher=lambda url: COOLPC_LISTING, rate_limit_seconds=0)

    monkeypatch.setattr(script, "CoolPCPriceProvider", _factory)

    rc = script.main(["--db", str(db), "--dry-run"])
    assert rc == 0


def test_run_background_job_price_update_with_fake_provider(tmp_path, monkeypatch):
    db = tmp_path / "x.db"
    seed_db(db)

    # Patch CoolPCPriceProvider in the JOBS module — that's the only place
    # PriceUpdateTask constructs a default provider.
    from pc_agent.background import jobs as jobs_mod
    real_cls = jobs_mod.CoolPCPriceProvider

    def _factory(*args, **kwargs):
        return real_cls(fetcher=lambda url: COOLPC_LISTING, rate_limit_seconds=0)

    monkeypatch.setattr(jobs_mod, "CoolPCPriceProvider", _factory)

    script = _load_script("run_background_job.py")
    rc = script.main(["price-update", "--db", str(db), "--dry-run"])
    assert rc == 0


# ---------------------------------------------------------------------------
# Import hygiene — pricing module + background NEVER reach recommend path
# ---------------------------------------------------------------------------

def test_orchestrator_does_not_import_pricing_update():
    """Live recommendation must not depend on the price update pipeline —
    Researcher uses `get_effective_price_for_component`, which is its
    own contract."""
    for f in Path(orchestrator_pkg.__file__).parent.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "pc_agent.pricing.update" not in text, (
            f"{f.name} imports pricing.update — must stay off the recommend path"
        )


def test_cli_recommend_does_not_import_pricing_update():
    for f in Path(cli_pkg.__file__).parent.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "pc_agent.pricing.update" not in text


def test_background_jobs_imports_pricing():
    """Sanity: the background task IS allowed to import pricing.update —
    that's the whole point."""
    jobs_path = Path(background_pkg.__file__).parent / "jobs.py"
    text = jobs_path.read_text(encoding="utf-8")
    assert "update_component_prices" in text
