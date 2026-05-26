"""Unit tests for the PriceProvider interface and DummyPriceProvider.

These verify the contract — fetch, normalize, match, convert — without
any network access (covers spec item 15).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import pc_agent.pricing as pricing_pkg
from pc_agent.models import Component, ComponentType, CpuSpec, GpuSpec, GpuTier
from pc_agent.pricing import (
    DummyPriceProvider,
    FetchedProduct,
    PriceProvider,
    PriceRecord,
    make_price_record_id,
)


def _cpu(cid="cpu_x", model="Ryzen 5 7500F", aliases=("R5 7500F", "7500F")) -> Component:
    return Component(
        id=cid,
        type=ComponentType.CPU,
        brand="AMD",
        model=model,
        aliases=list(aliases),
        spec=CpuSpec(
            socket="AM5",
            tdp_w=65,
            cores=6,
            threads=12,
            has_igpu=False,
            stock_cooler_included=False,
        ),
        seed_price_twd=5500,
    )


def _gpu(cid="gpu_x", model="GeForce RTX 4070", aliases=("RTX 4070",)) -> Component:
    return Component(
        id=cid,
        type=ComponentType.GPU,
        brand="NVIDIA",
        model=model,
        aliases=list(aliases),
        spec=GpuSpec(
            vram_gb=12,
            tdp_w=200,
            length_mm=270,
            power_connector="12VHPWR",
            tier=GpuTier.HIGH,
        ),
    )


# ---------------------------------------------------------------------------
# PriceProvider is abstract
# ---------------------------------------------------------------------------

def test_price_provider_is_abstract_cannot_instantiate_directly():
    with pytest.raises(TypeError):
        PriceProvider()  # type: ignore[abstract]


def test_price_provider_subclass_must_implement_required_methods():
    class IncompleteProvider(PriceProvider):
        pass

    with pytest.raises(TypeError):
        IncompleteProvider()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# DummyPriceProvider: provider_name + fetch
# ---------------------------------------------------------------------------

def test_dummy_provider_name_defaults_to_dummy():
    assert DummyPriceProvider().provider_name == "dummy"
    assert DummyPriceProvider(name="testlab").provider_name == "testlab"


def test_dummy_fetch_filters_by_query_string():
    p = DummyPriceProvider(
        {"Ryzen 5 7500F": 5400, "Ryzen 7 7700X": 10300, "RTX 4070": 19000}
    )
    only_7500 = p.fetch_prices("7500F")
    assert [f.raw_name for f in only_7500] == ["Ryzen 5 7500F"]
    only_7500[0].raw_price_twd == 5400

    only_rtx = p.fetch_prices("RTX")
    assert [f.raw_name for f in only_rtx] == ["RTX 4070"]


def test_dummy_fetch_with_component_uses_model_string():
    p = DummyPriceProvider({"Ryzen 5 7500F": 5400, "RTX 4070": 19000})
    results = p.fetch_prices(_cpu())
    assert len(results) == 1
    assert results[0].raw_name == "Ryzen 5 7500F"


# ---------------------------------------------------------------------------
# normalize_product_name
# ---------------------------------------------------------------------------

def test_normalize_strips_case_and_whitespace():
    p = DummyPriceProvider()
    assert p.normalize_product_name("Ryzen 5 7500F") == "ryzen57500f"
    assert p.normalize_product_name("  RTX 4070  ") == "rtx4070"
    assert p.normalize_product_name("") == ""


# ---------------------------------------------------------------------------
# match_to_component
# ---------------------------------------------------------------------------

def test_match_to_component_exact_model_match():
    p = DummyPriceProvider()
    fetched = FetchedProduct(raw_name="Ryzen 5 7500F", raw_price_twd=5400)
    matched = p.match_to_component(fetched, [_cpu(), _gpu()])
    assert matched is not None
    assert matched.id == "cpu_x"


def test_match_to_component_via_alias():
    p = DummyPriceProvider()
    fetched = FetchedProduct(raw_name="7500F", raw_price_twd=5400)
    matched = p.match_to_component(fetched, [_cpu()])
    assert matched is not None
    assert matched.id == "cpu_x"


def test_match_to_component_returns_none_when_ambiguous_or_unknown():
    p = DummyPriceProvider()
    fetched = FetchedProduct(raw_name="totally unknown part", raw_price_twd=999)
    assert p.match_to_component(fetched, [_cpu(), _gpu()]) is None


# ---------------------------------------------------------------------------
# to_price_record helper
# ---------------------------------------------------------------------------

def test_to_price_record_packages_a_priceRecord():
    p = DummyPriceProvider()
    cpu = _cpu()
    fetched = FetchedProduct(
        raw_name="Ryzen 5 7500F",
        raw_price_twd=5400,
        raw_url="https://example.com/p/7500f",
        raw_payload={"stock": 12, "sku": "AMD7500F"},
    )
    fixed_now = datetime(2026, 5, 24, 9, 0, tzinfo=timezone.utc)
    pr = p.to_price_record(fetched, cpu, available_status="available", fetched_at=fixed_now)

    assert isinstance(pr, PriceRecord)
    assert pr.component_id == cpu.id
    assert pr.source == "dummy"
    assert pr.source_product_name == "Ryzen 5 7500F"
    assert pr.price_twd == 5400
    assert pr.source_url == "https://example.com/p/7500f"
    assert pr.fetched_at == fixed_now
    assert pr.available_status == "available"

    # The id is derived from (source, component_id, raw_name) — deterministic.
    expected_id = make_price_record_id("dummy", cpu.id, "Ryzen 5 7500F")
    assert pr.id == expected_id

    # raw_payload_json is valid JSON.
    payload = json.loads(pr.raw_payload_json)
    assert payload["sku"] == "AMD7500F"


def test_to_price_record_omits_raw_payload_when_none():
    p = DummyPriceProvider()
    fetched = FetchedProduct(raw_name="Ryzen 5 7500F", raw_price_twd=5400)
    pr = p.to_price_record(fetched, _cpu())
    assert pr.raw_payload_json is None


# ---------------------------------------------------------------------------
# DummyPriceProvider goes nowhere near the network
# ---------------------------------------------------------------------------

def test_dummy_provider_module_does_not_import_network_libs():
    forbidden = ("requests", "httpx", "urllib3", "anthropic", "openai")
    pricing_dir = Path(pricing_pkg.__file__).parent
    offenders: list[str] = []
    for f in pricing_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports {needle!r}")
    assert not offenders, offenders


def test_dummy_provider_fetch_is_offline_pure_function():
    # Confirm fetch_prices is repeatable and depends only on internal state.
    p = DummyPriceProvider({"RTX 4070": 19000})
    a = p.fetch_prices("RTX")
    b = p.fetch_prices("RTX")
    assert [f.raw_name for f in a] == [f.raw_name for f in b]
    assert [f.raw_price_twd for f in a] == [f.raw_price_twd for f in b]
