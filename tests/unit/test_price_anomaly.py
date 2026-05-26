"""Unit tests for the price anomaly module + its integration with
`update_component_prices`.

The anomaly module is pure functions: no DB, no network, no LLM. The
integration tests inject a DummyPriceProvider with a synthetic listing
list so they never touch real CoolPC or PTT.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pc_agent.db import Repository, seed_db
from pc_agent.models.component import Component
from pc_agent.models.enums import ComponentType
from pc_agent.pricing import (
    DummyPriceProvider,
    FetchedProduct,
    PriceProvider,
    PriceUpdateReport,
    update_component_prices,
)
from pc_agent.pricing.anomaly import (
    PRICE_CEILING_TWD,
    PRICE_FLOOR_TWD,
    PriceAnomalyVerdict,
    SEED_DIVERGENCE_THRESHOLD,
    evaluate_listing,
    implausible_price_warning,
    name_similarity_too_weak,
    seed_divergence_warning,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cpu(
    id_: str = "cpu_amd_ryzen_5_7500f",
    model: str = "Ryzen 5 7500F",
    aliases: list[str] | None = None,
    seed_price_twd: int | None = 5500,
) -> Component:
    return Component(
        id=id_,
        type=ComponentType.CPU,
        brand="AMD",
        model=model,
        aliases=aliases if aliases is not None else ["R5 7500F", "7500F"],
        spec={
            "kind": "cpu",
            "socket": "AM5",
            "tdp_w": 65,
            "cores": 6,
            "threads": 12,
            "has_igpu": False,
            "stock_cooler_included": False,
        },
        seed_price_twd=seed_price_twd,
    )


@pytest.fixture()
def seeded_repo(tmp_path):
    db = tmp_path / "a.db"
    seed_db(db)
    r = Repository(db)
    yield r
    r.close()


class _FakeProvider(PriceProvider):
    """Returns a single, hand-tuned listing for the requested component."""

    def __init__(self, listings_by_id: dict[str, FetchedProduct | None]):
        self._listings = listings_by_id

    @property
    def provider_name(self) -> str:
        return "fake"

    def fetch_prices(self, component):
        cid = component.id if hasattr(component, "id") else component
        listing = self._listings.get(cid)
        return [listing] if listing is not None else []

    def normalize_product_name(self, raw_name: str) -> str:
        return (raw_name or "").lower().strip()

    def match_to_component(self, fetched, components):
        # Trust the test's pairing — return the only candidate.
        return components[0] if components else None


# ---------------------------------------------------------------------------
# implausible_price_warning
# ---------------------------------------------------------------------------

def test_implausible_price_none_returns_warning():
    assert implausible_price_warning(None, "x") is not None


def test_implausible_price_zero_returns_warning():
    assert implausible_price_warning(0, "x") is not None


def test_implausible_price_negative_returns_warning():
    assert implausible_price_warning(-100, "x") is not None


def test_implausible_price_too_low_returns_warning():
    assert implausible_price_warning(PRICE_FLOOR_TWD - 1, "x") is not None


def test_implausible_price_too_high_returns_warning():
    assert implausible_price_warning(PRICE_CEILING_TWD + 1, "x") is not None


def test_implausible_price_within_band_returns_none():
    assert implausible_price_warning(5000, "x") is None


# ---------------------------------------------------------------------------
# seed_divergence_warning
# ---------------------------------------------------------------------------

def test_seed_divergence_above_threshold_emits_warning():
    # seed 5500 vs price 10000 → ~82% higher → > 40% threshold
    w = seed_divergence_warning(10_000, 5_500, "cpu_x")
    assert w is not None
    assert "higher" in w
    assert "cpu_x" in w


def test_seed_divergence_below_threshold_returns_none():
    # seed 5500 vs price 5800 → ~5.5% → below threshold
    assert seed_divergence_warning(5_800, 5_500, "cpu_x") is None


def test_seed_divergence_drop_below_threshold_emits_warning():
    # 50% drop → flagged
    w = seed_divergence_warning(2_000, 5_500, "cpu_x")
    assert w is not None
    assert "lower" in w


def test_seed_divergence_no_seed_price_returns_none():
    assert seed_divergence_warning(5_000, None, "cpu_x") is None
    assert seed_divergence_warning(5_000, 0, "cpu_x") is None


def test_seed_divergence_threshold_default_matches_constant():
    # Confirm the constant is what we documented (40%) and that prices
    # comfortably above it warn while prices comfortably below it don't.
    assert SEED_DIVERGENCE_THRESHOLD == pytest.approx(0.40)
    # 30% delta — within tolerance.
    assert seed_divergence_warning(int(5_500 * 1.30), 5_500, "cpu_x") is None
    # 50% delta — clearly over tolerance.
    assert seed_divergence_warning(int(5_500 * 1.50), 5_500, "cpu_x") is not None


# ---------------------------------------------------------------------------
# name_similarity_too_weak
# ---------------------------------------------------------------------------

def test_name_similarity_strong_via_model_token_returns_none():
    comp = _cpu()
    assert name_similarity_too_weak("AMD Ryzen 5 7500F 六核心處理器", comp) is None


def test_name_similarity_via_alias_exact_match_returns_none():
    """Alias exact match should not trip the low-confidence rule."""
    comp = _cpu(aliases=["R5 7500F"])
    # Listing name is exactly the alias.
    assert name_similarity_too_weak("R5 7500F", comp) is None


def test_name_similarity_via_model_exact_match_returns_none():
    """Model exact match should not trip the low-confidence rule."""
    comp = _cpu(model="Ryzen 5 7500F", aliases=[])
    assert name_similarity_too_weak("Ryzen 5 7500F", comp) is None


def test_name_similarity_weak_returns_warning():
    # Listing name shares no substantive tokens with the model / aliases.
    comp = _cpu()
    assert name_similarity_too_weak("Some Unrelated Product XYZ", comp) is not None


def test_name_similarity_short_junk_tokens_count_as_weak():
    # All overlap is on tokens shorter than the MIN length — flagged.
    comp = _cpu(model="ZZZ-Long-Model", aliases=[])
    assert name_similarity_too_weak("a b c", comp) is not None


# ---------------------------------------------------------------------------
# evaluate_listing (combined verdict)
# ---------------------------------------------------------------------------

def test_evaluate_clean_listing_is_valid_no_warnings():
    comp = _cpu(seed_price_twd=5_500)
    listing = FetchedProduct(raw_name="AMD Ryzen 5 7500F 六核心處理器", raw_price_twd=5_600)
    v = evaluate_listing(listing, comp)
    assert isinstance(v, PriceAnomalyVerdict)
    assert v.is_valid is True
    assert v.warnings == []


def test_evaluate_seed_divergence_is_warning_not_skip():
    """> 40% diff produces a warning but the listing is still upserted."""
    comp = _cpu(seed_price_twd=5_500)
    listing = FetchedProduct(raw_name="AMD Ryzen 5 7500F 六核心處理器", raw_price_twd=10_000)
    v = evaluate_listing(listing, comp)
    assert v.is_valid is True
    assert len(v.warnings) == 1
    assert "higher" in v.warnings[0]


def test_evaluate_implausible_price_skips():
    comp = _cpu()
    listing = FetchedProduct(raw_name="AMD Ryzen 5 7500F", raw_price_twd=0)
    v = evaluate_listing(listing, comp)
    assert v.is_valid is False
    assert v.warnings


def test_evaluate_weak_name_match_skips():
    comp = _cpu()
    listing = FetchedProduct(raw_name="Mystery Product 9001", raw_price_twd=5_500)
    v = evaluate_listing(listing, comp)
    assert v.is_valid is False
    assert v.warnings


def test_verdict_has_inspectable_fields():
    """PriceAnomalyVerdict is a dataclass — fields are accessible as attrs."""
    v = PriceAnomalyVerdict(is_valid=False, warnings=["msg"])
    assert v.is_valid is False
    assert v.warnings == ["msg"]
    # Dataclass should expose its fields for downstream inspection.
    from dataclasses import fields
    field_names = {f.name for f in fields(PriceAnomalyVerdict)}
    assert field_names == {"is_valid", "warnings"}


# ---------------------------------------------------------------------------
# Integration: update_component_prices respects anomaly verdict
# ---------------------------------------------------------------------------

def test_seed_divergence_warning_flows_into_report_warnings(seeded_repo):
    # Seed price for 7500F is 5500; pump up to 12000 to cross 40%.
    provider = _FakeProvider({
        "cpu_amd_ryzen_5_7500f": FetchedProduct(
            raw_name="AMD Ryzen 5 7500F 六核心處理器",
            raw_price_twd=12_000,
        ),
    })
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f"]
    )
    assert report.matched_count == 1
    assert report.upserted_count == 1  # still upserted — warning is non-fatal
    assert report.skipped_count == 0
    assert report.warning_count >= 1
    assert any("higher" in w for w in report.warnings)


def test_warning_does_not_populate_errors(seeded_repo):
    """Warning ≠ error. errors list must stay empty so exit code is 0."""
    provider = _FakeProvider({
        "cpu_amd_ryzen_5_7500f": FetchedProduct(
            raw_name="AMD Ryzen 5 7500F 六核心處理器",
            raw_price_twd=12_000,  # large divergence
        ),
    })
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f"]
    )
    assert report.errors == []
    assert report.warning_count >= 1


def test_implausible_price_is_skipped_no_upsert(seeded_repo):
    """A listing with price below the floor must NOT land in component_prices."""
    provider = _FakeProvider({
        "cpu_amd_ryzen_5_7500f": FetchedProduct(
            raw_name="AMD Ryzen 5 7500F",
            raw_price_twd=10,  # well below PRICE_FLOOR_TWD
        ),
    })
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f"]
    )
    # NOTE: raw_price_twd=10 still passes the matcher's basic check, but
    # anomaly skips it.
    assert report.upserted_count == 0
    assert report.skipped_count == 1
    assert report.warning_count >= 1
    # And the DB has no fake-source row.
    rows = seeded_repo.list_prices_for_component("cpu_amd_ryzen_5_7500f")
    assert all(r.source != "fake" for r in rows)


def test_zero_price_in_listing_is_skipped(seeded_repo):
    """raw_price_twd=0 should never reach the DB."""
    provider = _FakeProvider({
        "cpu_amd_ryzen_5_7500f": FetchedProduct(
            raw_name="AMD Ryzen 5 7500F",
            raw_price_twd=0,
        ),
    })
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f"]
    )
    # raw_price_twd=0 is treated as missing by _pick_first_confident_match,
    # so it's actually counted as unmatched rather than skipped — either
    # way, nothing is upserted.
    assert report.upserted_count == 0
    rows = seeded_repo.list_prices_for_component("cpu_amd_ryzen_5_7500f")
    assert all(r.source != "fake" for r in rows)


def test_low_confidence_name_match_is_skipped_no_wrong_component(seeded_repo):
    """If a provider returns a listing whose name shares no substantive
    token with the target component, anomaly skips it — guards against
    'Pentium G4070' getting written to 'gpu_nvidia_rtx_4070'."""
    provider = _FakeProvider({
        "gpu_nvidia_rtx_4070": FetchedProduct(
            raw_name="Pentium G4070",  # only short overlap with '4070'
            raw_price_twd=5_500,
        ),
    })
    report = update_component_prices(
        seeded_repo, provider, component_ids=["gpu_nvidia_rtx_4070"]
    )
    # Either anomaly skips it, or the matcher rejects it first — but the
    # DB must be untouched and no row written under the wrong id.
    rows = seeded_repo.list_prices_for_component("gpu_nvidia_rtx_4070")
    assert all(r.source != "fake" for r in rows)
    assert report.upserted_count == 0


def test_report_json_round_trip_with_new_fields():
    """PriceUpdateReport with warnings + skipped_count must survive
    Pydantic JSON round-trip (used by scripts/run_mvp_demo.py)."""
    r = PriceUpdateReport(
        provider_name="fake",
        components_processed=2,
        matched_count=2,
        upserted_count=1,
        skipped_count=1,
        warning_count=2,
        warnings=["w1", "w2"],
        errors=[],
    )
    payload = r.model_dump(mode="json")
    assert payload["skipped_count"] == 1
    assert payload["warning_count"] == 2
    assert payload["warnings"] == ["w1", "w2"]

    parsed = PriceUpdateReport.model_validate(payload)
    assert parsed.skipped_count == 1
    assert parsed.warnings == ["w1", "w2"]


def test_warning_does_not_make_pipeline_fail(seeded_repo):
    """Errors list stays empty + at least one upsert happened — proves the
    pipeline succeeded despite warnings."""
    provider = _FakeProvider({
        "cpu_amd_ryzen_5_7500f": FetchedProduct(
            raw_name="AMD Ryzen 5 7500F 六核心處理器",
            raw_price_twd=12_000,  # warning-worthy divergence
        ),
    })
    report = update_component_prices(
        seeded_repo, provider, component_ids=["cpu_amd_ryzen_5_7500f"]
    )
    # Errors empty → exit code 0 in scripts/update_prices.py path.
    assert report.errors == []
    assert report.upserted_count == 1


# ---------------------------------------------------------------------------
# Import hygiene — anomaly module must stay tiny and self-contained
# ---------------------------------------------------------------------------

def test_pricing_anomaly_has_no_forbidden_imports():
    """anomaly.py is pure rules — it must not pull in any heavy modules.

    Failure here means someone tried to make anomaly call out to LLM /
    crawler / parser / DB / network. The right place for any such logic
    is the pipeline, not the rules module."""
    forbidden = (
        "pc_agent.builder",
        "pc_agent.scoring",
        "pc_agent.compatibility",
        "pc_agent.llm",
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.background",
        "pc_agent.forum_pipeline",
        "pc_agent.db",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
        "gx10",
    )
    from pc_agent.pricing import anomaly as anomaly_mod
    text = Path(anomaly_mod.__file__).read_text(encoding="utf-8")
    offenders = [
        n for n in forbidden
        if f"import {n}" in text or f"from {n}" in text
    ]
    assert not offenders, offenders
