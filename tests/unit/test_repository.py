"""Unit tests for the SQLite repository, seed loader, and effective-price logic.

Covers the spec's 16-item checklist. Tests 1–10 exercise the repository
directly; 11–12 exercise the price priority/staleness rules; 13–14 exercise
seed YAML validation and seed_db idempotency; 15 lives in
test_pricing_provider.py; 16 here as a static import check.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

import pc_agent.db as db_pkg
from pc_agent.db.repository import Repository
from pc_agent.db.seed import (
    DEFAULT_SEED_PATH,
    load_components_from_yaml,
    seed_db,
)
from pc_agent.models import (
    CaseSpec,
    Component,
    ComponentType,
    CoolerSpec,
    CpuSpec,
    FormFactor,
    GpuSpec,
    GpuTier,
    Interface,
    MbSpec,
    PsuSpec,
    RamGen,
    RamSpec,
    SsdSpec,
)
from pc_agent.models.scoring import ForumScore
from pc_agent.pricing import PriceRecord, make_price_record_id


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def repo(tmp_path):
    r = Repository(tmp_path / "test.db")
    r.initialize()
    yield r
    r.close()


def _cpu(cid="cpu_test", *, has_igpu=False, price=6000) -> Component:
    return Component(
        id=cid,
        type=ComponentType.CPU,
        brand="AMD",
        model="Ryzen Test",
        aliases=["RT-1", "Ryzen Test", "RTest"],
        spec=CpuSpec(
            socket="AM5",
            tdp_w=65,
            cores=6,
            threads=12,
            has_igpu=has_igpu,
            stock_cooler_included=False,
        ),
        seed_price_twd=price,
    )


def _gpu(cid="gpu_test") -> Component:
    return Component(
        id=cid,
        type=ComponentType.GPU,
        brand="NVIDIA",
        model="Test GPU",
        spec=GpuSpec(
            vram_gb=12,
            tdp_w=200,
            length_mm=270,
            power_connector="12VHPWR",
            tier=GpuTier.HIGH,
        ),
        seed_price_twd=18000,
    )


def _price(
    component_id: str,
    *,
    source: str,
    price_twd: int,
    fetched_at: datetime,
    source_product_name: str = "Test Product",
) -> PriceRecord:
    return PriceRecord(
        id=make_price_record_id(source, component_id, source_product_name),
        component_id=component_id,
        source=source,
        source_product_name=source_product_name,
        price_twd=price_twd,
        available_status="available",
        source_url=None,
        fetched_at=fetched_at,
    )


# ===========================================================================
# 1. Initialize schema from schema.sql
# ===========================================================================

def test_1_can_initialize_schema_in_temp_db(tmp_path):
    r = Repository(tmp_path / "fresh.db")
    r.initialize()
    # Tables exist and are queryable.
    for table in ("components", "component_prices", "forum_scores"):
        n = r._conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        assert n == 0
    # foreign_keys is on (PRAGMA is per-connection, set in __init__).
    fk = r._conn.execute("PRAGMA foreign_keys").fetchone()[0]
    assert fk == 1
    r.close()


# ===========================================================================
# 2. Upsert / get Component, round-trip Pydantic
# ===========================================================================

def test_2_upsert_and_get_component_roundtrip(repo):
    cpu = _cpu()
    repo.upsert_component(cpu)
    fetched = repo.get_component_by_id(cpu.id)
    assert fetched == cpu


def test_2b_upsert_is_idempotent_on_same_id(repo):
    cpu = _cpu()
    repo.upsert_component(cpu)
    repo.upsert_component(cpu)
    repo.upsert_component(cpu)
    assert len(repo.list_components()) == 1


def test_2c_upsert_updates_existing_component(repo):
    cpu = _cpu(price=6000)
    repo.upsert_component(cpu)
    updated = cpu.model_copy(update={"seed_price_twd": 6500})
    repo.upsert_component(updated)
    fetched = repo.get_component_by_id(cpu.id)
    assert fetched.seed_price_twd == 6500


# ===========================================================================
# 3. list_components_by_type
# ===========================================================================

def test_3_list_components_by_type(repo):
    repo.upsert_component(_cpu("cpu_a"))
    repo.upsert_component(_cpu("cpu_b"))
    repo.upsert_component(_gpu("gpu_a"))
    cpus = repo.list_components_by_type(ComponentType.CPU)
    gpus = repo.list_components_by_type(ComponentType.GPU)
    assert {c.id for c in cpus} == {"cpu_a", "cpu_b"}
    assert {c.id for c in gpus} == {"gpu_a"}
    assert repo.list_components_by_type(ComponentType.SSD) == []


# ===========================================================================
# 4. search_components_by_alias
# ===========================================================================

def test_4_search_by_alias_matches_aliases_model_or_id(repo):
    repo.upsert_component(_cpu("cpu_x"))
    by_alias = repo.search_components_by_alias("RT-1")
    by_model = repo.search_components_by_alias("Ryzen Test")
    by_id = repo.search_components_by_alias("cpu_x")
    not_found = repo.search_components_by_alias("nonexistent")
    assert {c.id for c in by_alias} == {"cpu_x"}
    assert {c.id for c in by_model} == {"cpu_x"}
    assert {c.id for c in by_id} == {"cpu_x"}
    assert not_found == []


# ===========================================================================
# 5. spec_json round-trips the discriminated union correctly
# ===========================================================================

def test_5_spec_json_preserves_discriminated_union_subtype(repo):
    gpu = _gpu()
    repo.upsert_component(gpu)
    fetched = repo.get_component_by_id(gpu.id)
    assert isinstance(fetched.spec, GpuSpec)
    assert fetched.spec.tier is GpuTier.HIGH
    assert fetched.spec.power_connector == "12VHPWR"


def test_5b_all_eight_spec_kinds_roundtrip_through_db(repo):
    parts = [
        Component(id="x_cpu", type=ComponentType.CPU, brand="b", model="m", spec=CpuSpec(
            socket="AM5", tdp_w=65, cores=6, threads=12,
            has_igpu=False, stock_cooler_included=False)),
        Component(id="x_gpu", type=ComponentType.GPU, brand="b", model="m", spec=GpuSpec(
            vram_gb=12, tdp_w=200, length_mm=270, power_connector="8pin", tier=GpuTier.MID)),
        Component(id="x_mb", type=ComponentType.MB, brand="b", model="m", spec=MbSpec(
            socket="LGA1700", form_factor=FormFactor.MATX, ram_gen=RamGen.DDR5,
            ram_slots=4, m2_slots=2, chipset="B760")),
        Component(id="x_ram", type=ComponentType.RAM, brand="b", model="m", spec=RamSpec(
            gen=RamGen.DDR5, capacity_gb=32, speed_mhz=6000, modules=2)),
        Component(id="x_ssd", type=ComponentType.SSD, brand="b", model="m", spec=SsdSpec(
            capacity_gb=1000, interface=Interface.NVME, read_mb_s=7000)),
        Component(id="x_psu", type=ComponentType.PSU, brand="b", model="m", spec=PsuSpec(
            wattage=750, efficiency="80+ Gold", modular_bool=True)),
        Component(id="x_case", type=ComponentType.CASE, brand="b", model="m", spec=CaseSpec(
            form_factor_support=[FormFactor.ATX, FormFactor.MATX],
            max_gpu_length_mm=360, max_cooler_height_mm=165)),
        Component(id="x_cooler", type=ComponentType.COOLER, brand="b", model="m", spec=CoolerSpec(
            socket_support=["AM4", "AM5", "LGA1700"],
            tdp_rating_w=180, height_mm=158, noise_db=27.5)),
    ]
    for p in parts:
        repo.upsert_component(p)
    for p in parts:
        fetched = repo.get_component_by_id(p.id)
        assert fetched == p
        assert type(fetched.spec) is type(p.spec)


# ===========================================================================
# 6. ForumScore upsert / get
# ===========================================================================

def test_6_forum_score_upsert_and_get(repo):
    cpu = _cpu()
    repo.upsert_component(cpu)
    fs = ForumScore(
        component_id=cpu.id,
        positive_score=0.7, negative_score=0.1,
        controversy_score=0.13, evidence_count=15,
        recency_score=0.9, final_forum_score=0.6,
    )
    repo.upsert_forum_score(fs)
    fetched = repo.get_forum_score_by_component_id(cpu.id)
    assert fetched.positive_score == 0.7
    assert fetched.evidence_count == 15
    # upsert updates in place
    repo.upsert_forum_score(fs.model_copy(update={"evidence_count": 30}))
    assert repo.get_forum_score_by_component_id(cpu.id).evidence_count == 30
    assert len(repo.list_forum_scores()) == 1


# ===========================================================================
# 7. ForumScore foreign-key enforcement
# ===========================================================================

def test_7_forum_score_rejects_unknown_component_id(repo):
    fs = ForumScore(
        component_id="does_not_exist",
        positive_score=0.5, negative_score=0.0,
        controversy_score=0.0, evidence_count=1,
        recency_score=1.0, final_forum_score=0.5,
    )
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_forum_score(fs)


# ===========================================================================
# 8. ComponentPrice upsert / get
# ===========================================================================

def test_8_component_price_upsert_and_get(repo):
    cpu = _cpu()
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    pr = _price(cpu.id, source="coolpc", price_twd=5400, fetched_at=now)
    repo.upsert_component_price(pr)
    latest = repo.get_latest_price_for_component(cpu.id)
    assert latest is not None
    assert latest.price_twd == 5400
    assert latest.source == "coolpc"

    # Upserting the same (component, source, name) updates in place.
    pr2 = _price(cpu.id, source="coolpc", price_twd=5300, fetched_at=now + timedelta(hours=1))
    repo.upsert_component_price(pr2)
    rows = repo.list_prices_for_component(cpu.id)
    assert len(rows) == 1
    assert rows[0].price_twd == 5300


# ===========================================================================
# 9. ComponentPrice foreign-key enforcement
# ===========================================================================

def test_9_component_price_rejects_unknown_component_id(repo):
    pr = _price(
        "nonexistent_cpu",
        source="coolpc",
        price_twd=5000,
        fetched_at=datetime.now(timezone.utc),
    )
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_component_price(pr)


# ===========================================================================
# 10. get_latest_price_for_component
# ===========================================================================

def test_10_get_latest_price_returns_most_recent_across_sources(repo):
    cpu = _cpu()
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    repo.upsert_component_price(_price(cpu.id, source="forum", price_twd=5200, fetched_at=now - timedelta(days=10)))
    repo.upsert_component_price(_price(cpu.id, source="coolpc", price_twd=5400, fetched_at=now - timedelta(hours=2)))
    repo.upsert_component_price(_price(cpu.id, source="manual", price_twd=5350, fetched_at=now - timedelta(days=1)))

    latest = repo.get_latest_price_for_component(cpu.id)
    assert latest.source == "coolpc"
    assert latest.price_twd == 5400


def test_10b_list_latest_prices_by_source(repo):
    cpu_a = _cpu("cpu_a")
    cpu_b = _cpu("cpu_b")
    repo.upsert_component(cpu_a)
    repo.upsert_component(cpu_b)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    repo.upsert_component_price(_price(cpu_a.id, source="coolpc", price_twd=5400, fetched_at=now - timedelta(hours=5)))
    repo.upsert_component_price(_price(cpu_a.id, source="coolpc", price_twd=5500, fetched_at=now - timedelta(hours=1), source_product_name="alt"))
    repo.upsert_component_price(_price(cpu_b.id, source="coolpc", price_twd=9000, fetched_at=now - timedelta(hours=3)))

    latest = repo.list_latest_prices_by_source("coolpc")
    by_comp = {p.component_id: p for p in latest}
    assert by_comp[cpu_a.id].price_twd == 5500
    assert by_comp[cpu_b.id].price_twd == 9000


# ===========================================================================
# 11. Effective price prefers fresh coolpc
# ===========================================================================

def test_11_effective_price_prefers_fresh_coolpc(repo):
    cpu = _cpu(price=5500)
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    repo.upsert_component_price(_price(cpu.id, source="coolpc", price_twd=5400, fetched_at=now - timedelta(hours=2)))
    repo.upsert_component_price(_price(cpu.id, source="forum", price_twd=5200, fetched_at=now - timedelta(days=1)))

    eff = repo.get_effective_price_for_component(cpu.id, now=now)
    assert eff is not None
    assert eff.source == "coolpc"
    assert eff.price_twd == 5400
    assert eff.is_fresh is True


def test_11b_effective_price_uses_forum_when_no_coolpc(repo):
    cpu = _cpu(price=5500)
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    repo.upsert_component_price(_price(cpu.id, source="forum", price_twd=5200, fetched_at=now - timedelta(days=5)))

    eff = repo.get_effective_price_for_component(cpu.id, now=now)
    assert eff.source == "forum"
    assert eff.price_twd == 5200
    assert eff.is_fresh is True


# ===========================================================================
# 12. Stale coolpc falls back to seed
# ===========================================================================

def test_12_stale_coolpc_falls_back_to_seed(repo):
    cpu = _cpu(price=5500)
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    # CoolPC price older than 24 h → stale.
    repo.upsert_component_price(_price(cpu.id, source="coolpc", price_twd=5400, fetched_at=now - timedelta(hours=48)))

    eff = repo.get_effective_price_for_component(cpu.id, now=now)
    assert eff.source == "seed_fallback"
    assert eff.price_twd == 5500
    assert eff.is_fresh is False
    assert eff.fetched_at is None


def test_12b_stale_forum_also_falls_back_to_seed(repo):
    cpu = _cpu(price=5500)
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    # Forum price older than 30 d → stale.
    repo.upsert_component_price(_price(cpu.id, source="forum", price_twd=5200, fetched_at=now - timedelta(days=45)))

    eff = repo.get_effective_price_for_component(cpu.id, now=now)
    assert eff.source == "seed_fallback"
    assert eff.price_twd == 5500


def test_12c_no_prices_and_no_seed_returns_none(repo):
    cpu = _cpu(price=None)  # type: ignore[arg-type]
    cpu = cpu.model_copy(update={"seed_price_twd": None})
    repo.upsert_component(cpu)
    eff = repo.get_effective_price_for_component(cpu.id)
    assert eff is None


# ===========================================================================
# 13. Every seed YAML entry validates against Component
# ===========================================================================

def test_13_seed_yaml_all_components_validate():
    components = load_components_from_yaml(DEFAULT_SEED_PATH)
    assert len(components) >= 30  # spec lower bound
    # Every type appears at least once.
    types = {c.type for c in components}
    assert types == set(ComponentType)


def test_13b_seed_yaml_loads_directly_via_yaml_safe_load():
    # Belt-and-braces: validate again without going through our helper.
    with open(DEFAULT_SEED_PATH, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    for entry in raw["components"]:
        Component.model_validate(entry)


# ===========================================================================
# 14. seed_db is idempotent
# ===========================================================================

def test_14_seed_db_is_idempotent(tmp_path):
    db_path = tmp_path / "seed.db"
    n1 = seed_db(db_path)
    r1 = Repository(db_path)
    count1 = len(r1.list_components())
    r1.close()

    n2 = seed_db(db_path)
    r2 = Repository(db_path)
    count2 = len(r2.list_components())
    r2.close()

    assert n1 == n2 == count1 == count2
    assert count1 >= 30


# ===========================================================================
# 16. db / pricing packages do not import forbidden modules
# ===========================================================================

# ===========================================================================
# source_product_name dedup (NULL key issue prevention)
# ===========================================================================

def test_default_empty_source_product_name_dedupes(repo):
    """Two upserts with the default (empty) source_product_name must collapse
    to a single row — the UNIQUE key works because the empty string is not NULL."""
    cpu = _cpu()
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    pr1 = PriceRecord(
        id=make_price_record_id("manual", cpu.id, ""),
        component_id=cpu.id,
        source="manual",
        # source_product_name defaults to ""
        price_twd=5000,
        fetched_at=now,
    )
    pr2 = PriceRecord(
        id=make_price_record_id("manual", cpu.id, ""),
        component_id=cpu.id,
        source="manual",
        price_twd=5100,
        fetched_at=now + timedelta(hours=1),
    )
    repo.upsert_component_price(pr1)
    repo.upsert_component_price(pr2)
    rows = repo.list_prices_for_component(cpu.id)
    assert len(rows) == 1
    assert rows[0].price_twd == 5100  # later upsert wins


def test_same_natural_key_collapses_to_one_row(repo):
    """component_id + source + source_product_name is the natural key — repeated
    upserts must update in place, regardless of how the PriceRecord.id is set."""
    cpu = _cpu()
    repo.upsert_component(cpu)
    now = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    name = "Ryzen 5 7500F 盒"
    pr_a = PriceRecord(
        id=make_price_record_id("coolpc", cpu.id, name),
        component_id=cpu.id, source="coolpc", source_product_name=name,
        price_twd=5400, fetched_at=now,
    )
    pr_b = PriceRecord(
        id=make_price_record_id("coolpc", cpu.id, name),
        component_id=cpu.id, source="coolpc", source_product_name=name,
        price_twd=5300, fetched_at=now + timedelta(hours=2),
    )
    repo.upsert_component_price(pr_a)
    repo.upsert_component_price(pr_b)
    rows = repo.list_prices_for_component(cpu.id)
    assert len(rows) == 1
    assert rows[0].price_twd == 5300
    assert rows[0].source_product_name == name


def test_db_rejects_explicit_null_source_product_name(repo):
    """Defence in depth: even if Python somehow bypasses the pydantic default,
    the DB column is NOT NULL so a raw insert with NULL fails."""
    cpu = _cpu()
    repo.upsert_component(cpu)
    with pytest.raises(sqlite3.IntegrityError):
        repo._conn.execute(
            """
            INSERT INTO component_prices (
                id, component_id, source, source_product_name,
                price_twd, available_status, fetched_at
            ) VALUES (?, ?, ?, NULL, ?, ?, ?)
            """,
            ("raw_x", cpu.id, "coolpc", 5400, "unknown",
             datetime.now(timezone.utc).isoformat()),
        )


# ===========================================================================
# raw_payload_json must be valid JSON
# ===========================================================================

def test_price_record_rejects_invalid_json_payload():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        PriceRecord(
            id="x", component_id="cpu_x", source="manual",
            price_twd=5000,
            fetched_at=datetime(2026, 5, 24, tzinfo=timezone.utc),
            raw_payload_json="<html>not valid json</html>",
        )


def test_price_record_accepts_valid_json_payload():
    pr = PriceRecord(
        id="x", component_id="cpu_x", source="manual",
        price_twd=5000,
        fetched_at=datetime(2026, 5, 24, tzinfo=timezone.utc),
        raw_payload_json='{"html_snippet": "<div>x</div>", "matched_by": "alias"}',
    )
    assert pr.raw_payload_json.startswith("{")


# ===========================================================================
# forum_posts / forum_comments / extracted_builds (new in this milestone)
# ===========================================================================

def _make_post(post_id: str = "M.1714198425.A.B7C") -> "ForumPost":
    from pc_agent.models.forum import ForumPost
    return ForumPost(
        id=post_id,
        source="ptt",
        board="PC_Shopping",
        author="user01",
        title="[菜單] 50k gaming",
        posted_at=datetime(2024, 4, 27, tzinfo=timezone.utc),
        body_text="CPU: i5\nGPU: RTX 4070",
        url=f"https://www.ptt.cc/bbs/PC_Shopping/{post_id}.html",
    )


def test_upsert_forum_post_roundtrip(repo):
    post = _make_post()
    repo.upsert_forum_post(post)
    fetched = repo.get_forum_post_by_id(post.id)
    assert fetched is not None
    assert fetched.id == post.id
    assert fetched.source == "ptt"
    assert fetched.title == post.title


def test_upsert_forum_post_is_idempotent(repo):
    post = _make_post()
    repo.upsert_forum_post(post)
    repo.upsert_forum_post(post)
    assert len(repo.list_forum_posts()) == 1


def test_list_forum_posts_filters_by_source_and_status(repo):
    from pc_agent.models.enums import ParseStatus
    p1 = _make_post("M.1.A.AAA")
    p2 = _make_post("M.2.A.BBB").model_copy(update={"parse_status": ParseStatus.PARSED})
    repo.upsert_forum_post(p1)
    repo.upsert_forum_post(p2)
    parsed = repo.list_forum_posts(status=ParseStatus.PARSED)
    assert {p.id for p in parsed} == {"M.2.A.BBB"}
    pending = repo.list_forum_posts(status=ParseStatus.PENDING)
    assert {p.id for p in pending} == {"M.1.A.AAA"}


def test_upsert_forum_comment_roundtrip(repo):
    from pc_agent.models.enums import CommentType
    from pc_agent.models.forum import ForumComment
    post = _make_post()
    repo.upsert_forum_post(post)
    comment = ForumComment(
        id="c1",
        post_id=post.id,
        author="user02",
        commented_at=datetime(2024, 4, 27, 13, 0, tzinfo=timezone.utc),
        text="推 7500F 比較香",
        comment_type=CommentType.PUSH,
    )
    repo.upsert_forum_comment(comment)
    rows = repo.list_comments_by_post_id(post.id)
    assert len(rows) == 1
    assert rows[0].author == "user02"
    assert rows[0].comment_type is CommentType.PUSH


def test_upsert_forum_comment_rejects_unknown_post_id(repo):
    from pc_agent.models.enums import CommentType
    from pc_agent.models.forum import ForumComment
    comment = ForumComment(
        id="c1",
        post_id="nonexistent_post",
        author="u",
        commented_at=datetime(2024, 4, 27, tzinfo=timezone.utc),
        text="x",
        comment_type=CommentType.PUSH,
    )
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_forum_comment(comment)


def test_upsert_extracted_build_roundtrip(repo):
    from pc_agent.models.enums import ComponentType, ExtractedBy
    from pc_agent.models.forum import ExtractedBuild, ExtractedItem
    post = _make_post()
    repo.upsert_forum_post(post)
    build = ExtractedBuild(
        id=f"eb:{post.id}",
        post_id=post.id,
        budget_twd=50_000,
        usage_label="gaming",
        items={
            ComponentType.CPU: ExtractedItem(
                component_id="cpu_intel_core_i5_14400f",
                raw_text="Intel Core i5-14400F",
                price_twd=6200,
                confidence=0.9,
            ),
            ComponentType.GPU: ExtractedItem(
                component_id=None,
                raw_text="某個未知顯卡",
                price_twd=None,
                confidence=0.3,
            ),
        },
        extracted_by=ExtractedBy.REGEX,
        schema_valid=True,
    )
    repo.upsert_extracted_build(build)
    rows = repo.list_extracted_builds_by_post_id(post.id)
    assert len(rows) == 1
    restored = rows[0]
    assert restored.items[ComponentType.CPU].component_id == "cpu_intel_core_i5_14400f"
    assert restored.items[ComponentType.CPU].price_twd == 6200
    assert restored.items[ComponentType.GPU].component_id is None
    assert restored.schema_valid is True


def test_upsert_extracted_build_rejects_unknown_post_id(repo):
    from pc_agent.models.enums import ExtractedBy
    from pc_agent.models.forum import ExtractedBuild
    build = ExtractedBuild(
        id="eb:nope",
        post_id="nonexistent_post",
        items={},
        extracted_by=ExtractedBy.REGEX,
        schema_valid=False,
    )
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_extracted_build(build)


def test_16_db_and_pricing_packages_have_no_forbidden_imports():
    forbidden = (
        "pc_agent.builder",
        "pc_agent.compatibility",
        "pc_agent.scoring",
        "pc_agent.llm",
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.background",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "sqlalchemy",
        "hermes",
    )
    package_dirs: list[Path] = [Path(db_pkg.__file__).parent]
    import pc_agent.pricing as pricing_pkg
    package_dirs.append(Path(pricing_pkg.__file__).parent)

    offenders: list[str] = []
    for pkg_dir in package_dirs:
        for f in pkg_dir.glob("*.py"):
            text = f.read_text(encoding="utf-8")
            for needle in forbidden:
                if f"import {needle}" in text or f"from {needle}" in text:
                    offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
