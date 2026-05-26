"""Unit tests for Parser L2 (alias normalisation) and the pipeline."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from pc_agent.db import seed_db
from pc_agent.db.repository import Repository
from pc_agent.models.enums import ComponentType, ExtractedBy, ParseStatus
from pc_agent.models.forum import ExtractedItem, ForumPost
from pc_agent.parser import (
    DEFAULT_ALIAS_PATH,
    load_alias_dict,
    normalize_items,
    parse_post,
    pipeline_process,
)


# ---------------------------------------------------------------------------
# load_alias_dict
# ---------------------------------------------------------------------------

def test_load_alias_dict_returns_non_empty_mapping():
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)
    assert isinstance(aliases, dict)
    assert len(aliases) >= 30
    assert "R5 7500F" in aliases
    assert aliases["R5 7500F"] == "cpu_amd_ryzen_5_7500f"


def test_load_alias_dict_rejects_malformed_file(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("not a mapping with aliases key\n", encoding="utf-8")
    with pytest.raises((ValueError, Exception)):
        load_alias_dict(bad)


# ---------------------------------------------------------------------------
# normalize_items — exact / substring / no-match
# ---------------------------------------------------------------------------

def _item(text: str) -> ExtractedItem:
    return ExtractedItem(raw_text=text, confidence=0.8)


def test_normalize_exact_alias_match_assigns_component_id():
    out = normalize_items(
        {ComponentType.CPU: _item("R5 7500F")},
        alias_dict={"R5 7500F": "cpu_amd_ryzen_5_7500f"},
    )
    assert out[ComponentType.CPU].component_id == "cpu_amd_ryzen_5_7500f"
    # Confidence should not exceed 1.0.
    assert out[ComponentType.CPU].confidence <= 1.0


def test_normalize_alias_match_is_case_insensitive():
    out = normalize_items(
        {ComponentType.CPU: _item("r5 7500f")},
        alias_dict={"R5 7500F": "cpu_amd_ryzen_5_7500f"},
    )
    assert out[ComponentType.CPU].component_id == "cpu_amd_ryzen_5_7500f"


def test_normalize_substring_match_picks_longest_alias():
    out = normalize_items(
        {ComponentType.CPU: _item("AMD Ryzen 5 7500F (Wraith Stealth, OEM)")},
        alias_dict={
            "7500F": "cpu_short",
            "Ryzen 5 7500F": "cpu_long",
        },
    )
    # Longest alias wins.
    assert out[ComponentType.CPU].component_id == "cpu_long"


def test_normalize_no_match_keeps_raw_text_and_component_id_none():
    out = normalize_items(
        {ComponentType.CPU: _item("完全不認識的型號 X1234")},
        alias_dict={"R5 7500F": "cpu_amd_ryzen_5_7500f"},
    )
    assert out[ComponentType.CPU].component_id is None
    assert out[ComponentType.CPU].raw_text == "完全不認識的型號 X1234"


def test_normalize_preserves_pre_assigned_component_id():
    pre = ExtractedItem(
        component_id="cpu_preset",
        raw_text="anything",
        confidence=0.9,
    )
    out = normalize_items(
        {ComponentType.CPU: pre},
        alias_dict={"anything": "cpu_other"},
    )
    assert out[ComponentType.CPU].component_id == "cpu_preset"


def test_normalize_handles_empty_items_dict():
    assert normalize_items({}, alias_dict={"foo": "bar"}) == {}


# ---------------------------------------------------------------------------
# parse_post — end-to-end L1 + L2
# ---------------------------------------------------------------------------

def _make_post(body: str) -> ForumPost:
    return ForumPost(
        id="M.1714198425.A.B7C",
        source="ptt",
        board="PC_Shopping",
        author="user01",
        title="[菜單] 50k 遊戲機",
        posted_at=datetime(2024, 4, 27, tzinfo=timezone.utc),
        body_text=body,
        url="https://www.ptt.cc/bbs/PC_Shopping/M.1714198425.A.B7C.html",
    )


def test_parse_post_produces_extracted_build_with_component_ids():
    post = _make_post(
        "CPU: Intel Core i5-14400F - 6200\n"
        "GPU: RTX 4070 - 18000\n"
        "PSU: Seasonic Focus GX-650 - 2500\n"
    )
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)
    build = parse_post(post, alias_dict=aliases)

    assert build.post_id == post.id
    assert build.extracted_by is ExtractedBy.REGEX
    assert build.schema_valid is True
    assert build.items[ComponentType.CPU].component_id == "cpu_intel_core_i5_14400f"
    assert build.items[ComponentType.GPU].component_id == "gpu_nvidia_rtx_4070"
    assert build.items[ComponentType.PSU].component_id == "psu_seasonic_focus_gx_650"


def test_parse_post_non_menu_post_returns_empty_items_and_schema_invalid():
    post = _make_post("這是一篇閒聊文章，沒有菜單格式。")
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)
    build = parse_post(post, alias_dict=aliases)
    assert build.items == {}
    assert build.schema_valid is False


# ---------------------------------------------------------------------------
# pipeline_process — persists to DB and updates parse_status
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded_repo(tmp_path):
    db_path = tmp_path / "p.db"
    seed_db(db_path)
    r = Repository(db_path)
    yield r
    r.close()


def test_pipeline_process_persists_extracted_build_and_marks_parsed(seeded_repo):
    post = _make_post(
        "CPU: Intel Core i5-14400F\n"
        "GPU: RTX 4070 - 18000\n"
    )
    seeded_repo.upsert_forum_post(post)
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)
    build = pipeline_process(post, seeded_repo, alias_dict=aliases)

    assert build is not None
    assert build.items[ComponentType.CPU].component_id == "cpu_intel_core_i5_14400f"

    refreshed = seeded_repo.get_forum_post_by_id(post.id)
    assert refreshed.parse_status is ParseStatus.PARSED

    persisted = seeded_repo.list_extracted_builds_by_post_id(post.id)
    assert len(persisted) == 1
    assert persisted[0].items[ComponentType.CPU].component_id == "cpu_intel_core_i5_14400f"


def test_pipeline_process_marks_no_build_when_body_has_no_menu(seeded_repo):
    post = _make_post("這是一篇問題文。")
    seeded_repo.upsert_forum_post(post)
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)
    result = pipeline_process(post, seeded_repo, alias_dict=aliases)
    assert result is None
    refreshed = seeded_repo.get_forum_post_by_id(post.id)
    assert refreshed.parse_status is ParseStatus.NO_BUILD
