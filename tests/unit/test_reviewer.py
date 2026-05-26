"""Unit tests for the Reviewer Agent."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import pc_agent.agents as agents_pkg
import pc_agent.reviewer as reviewer_pkg
from pc_agent.agents.reviewer import recompute_forum_scores
from pc_agent.db import Repository, seed_db
from pc_agent.models.component import Component, CpuSpec, GpuSpec
from pc_agent.models.enums import (
    CommentType,
    ComponentType,
    GpuTier,
    ParseStatus,
    Sentiment,
)
from pc_agent.models.forum import ForumComment, ForumPost
from pc_agent.reviewer import (
    CommentMention,
    analyze_sentiment,
    compute_forum_score_for_component,
    detect_mentions,
    has_reasoning,
    is_subjective,
    recency_weight,
    specificity_weight,
    subjectivity_weight,
)

NOW = datetime(2024, 5, 1, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _cpu(cid="cpu_amd_ryzen_5_7500f", model="Ryzen 5 7500F",
         aliases=("R5 7500F", "7500F")) -> Component:
    return Component(
        id=cid, type=ComponentType.CPU, brand="AMD", model=model,
        aliases=list(aliases),
        spec=CpuSpec(
            socket="AM5", tdp_w=65, cores=6, threads=12,
            has_igpu=False, stock_cooler_included=False,
        ),
        seed_price_twd=5500,
    )


def _gpu(cid="gpu_nvidia_rtx_4070", model="GeForce RTX 4070",
        aliases=("RTX 4070", "4070")) -> Component:
    return Component(
        id=cid, type=ComponentType.GPU, brand="NVIDIA", model=model,
        aliases=list(aliases),
        spec=GpuSpec(
            vram_gb=12, tdp_w=200, length_mm=270,
            power_connector="12VHPWR", tier=GpuTier.HIGH,
        ),
    )


# ---------------------------------------------------------------------------
# 1–4: Mention detection
# ---------------------------------------------------------------------------

def test_mention_detection_from_alias_dict():
    text = "推 R5 7500F 真香"
    mentions = detect_mentions(
        text, components=[], alias_dict={"R5 7500F": "cpu_amd_ryzen_5_7500f"}
    )
    assert mentions == {"cpu_amd_ryzen_5_7500f"}


def test_mention_detection_from_component_model():
    cpu = _cpu()
    text = "Ryzen 5 7500F 性能不錯"
    mentions = detect_mentions(text, components=[cpu], alias_dict={})
    assert mentions == {cpu.id}


def test_mention_detection_one_comment_multiple_components():
    cpu = _cpu()
    gpu = _gpu()
    text = "推 R5 7500F + RTX 4070 香爆"
    mentions = detect_mentions(
        text,
        components=[cpu, gpu],
        alias_dict={"R5 7500F": cpu.id, "RTX 4070": gpu.id},
    )
    assert mentions == {cpu.id, gpu.id}


def test_mention_detection_no_match_returns_empty_set():
    cpu = _cpu()
    text = "今天天氣不錯"
    mentions = detect_mentions(text, components=[cpu], alias_dict={})
    assert mentions == set()


def test_mention_detection_short_aliases_filtered_out():
    # Aliases shorter than 2 chars are dangerous (one-letter substrings).
    cpu = _cpu(cid="x", model="X")
    text = "Some text with X letters"
    mentions = detect_mentions(text, components=[cpu], alias_dict={"X": "x"})
    assert mentions == set()


# ---------------------------------------------------------------------------
# 5–9: Sentiment & override rules
# ---------------------------------------------------------------------------

def test_push_tag_defaults_to_positive():
    assert analyze_sentiment("推一個", CommentType.PUSH) is Sentiment.POSITIVE


def test_boo_tag_defaults_to_negative():
    # Use neutral text so the tag drives the result.
    assert analyze_sentiment("這顆", CommentType.BOO) is Sentiment.NEGATIVE


def test_arrow_tag_defaults_to_neutral():
    assert analyze_sentiment("hmm", CommentType.ARROW) is Sentiment.NEUTRAL


def test_negative_keyword_overrides_push_tag():
    # '不推這顆' contains the '推' substring of POSITIVE_KEYWORDS, but the
    # negation strip handles that.
    assert analyze_sentiment("不推這顆", CommentType.PUSH) is Sentiment.NEGATIVE


def test_negative_keyword_散熱差_overrides_push_tag():
    assert analyze_sentiment("散熱差", CommentType.PUSH) is Sentiment.NEGATIVE


def test_positive_keyword_overrides_arrow_tag():
    assert analyze_sentiment("可以一戰", CommentType.ARROW) is Sentiment.POSITIVE


def test_both_polarity_keywords_yields_neutral_mixed():
    assert analyze_sentiment("推但太貴", CommentType.PUSH) is Sentiment.NEUTRAL


# ---------------------------------------------------------------------------
# 10: has_reasoning
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text, expected",
    [
        ("因為效能比較好", True),
        ("散熱不錯，溫度低", True),
        ("功耗 65W 很省電", True),
        ("BIOS 需要更新", True),
        ("CP 高", True),
        ("推", False),
        ("笑死", False),
        ("直上", False),
    ],
)
def test_has_reasoning(text, expected):
    assert has_reasoning(text) is expected


# ---------------------------------------------------------------------------
# 11: subjectivity_flag
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text, expected",
    [
        ("笑死", True),
        ("信仰", True),
        ("無腦推", True),
        ("直上 4090", True),
        ("不如直上", True),
        ("反串吧", True),
        ("N卡", True),               # bare card chant (short, no reasoning)
        ("A 卡", True),
        ("N 卡 效能比較好", False),    # reasoning present
        ("推 RTX 4070 散熱不錯", False),  # specific model + reasoning
        ("因為價格", False),
    ],
)
def test_is_subjective(text, expected):
    assert is_subjective(text) is expected


# ---------------------------------------------------------------------------
# 12: recency_weight uses injectable `now`
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "days_ago, expected",
    [
        (0, 1.0),
        (5, 1.0),
        (7, 1.0),
        (15, 0.7),
        (30, 0.7),
        (60, 0.4),
        (89, 0.4),
        (90, 0.4),
        (91, 0.2),
        (365, 0.2),
    ],
)
def test_recency_weight_buckets(days_ago, expected):
    when = NOW - timedelta(days=days_ago)
    assert recency_weight(when, now=NOW) == expected


def test_recency_weight_none_returns_half():
    assert recency_weight(None, now=NOW) == 0.5


# ---------------------------------------------------------------------------
# 13 & 14: specificity / subjectivity weights
# ---------------------------------------------------------------------------

def test_specificity_weight():
    assert specificity_weight(True) == 1.5
    assert specificity_weight(False) == 0.5


def test_subjectivity_weight():
    assert subjectivity_weight(True) == 0.3
    assert subjectivity_weight(False) == 1.0


# ---------------------------------------------------------------------------
# 15: evidence_count is distinct post_id count
# ---------------------------------------------------------------------------

def _mention(post_id, *, days_ago=0, sentiment=Sentiment.POSITIVE,
             reasoning=False, subjective=False, comment_id="c") -> CommentMention:
    return CommentMention(
        post_id=post_id,
        comment_id=comment_id,
        when=NOW - timedelta(days=days_ago),
        sentiment=sentiment,
        has_reasoning=reasoning,
        subjective=subjective,
    )


def test_evidence_count_uses_distinct_post_ids():
    mentions = [
        _mention("p1", comment_id="c1"),
        _mention("p1", comment_id="c2"),
        _mention("p2", comment_id="c3"),
        _mention("p3", comment_id="c4"),
    ]
    score = compute_forum_score_for_component("cpu_x", mentions, now=NOW)
    assert score.evidence_count == 3


# ---------------------------------------------------------------------------
# 16: controversy_score rises when both polarities present
# ---------------------------------------------------------------------------

def test_controversy_high_when_positive_and_negative_balanced():
    mentions = [
        _mention("p1", sentiment=Sentiment.POSITIVE, reasoning=True),
        _mention("p2", sentiment=Sentiment.POSITIVE, reasoning=True),
        _mention("p3", sentiment=Sentiment.NEGATIVE, reasoning=True),
        _mention("p4", sentiment=Sentiment.NEGATIVE, reasoning=True),
    ]
    score = compute_forum_score_for_component("cpu_x", mentions, now=NOW)
    assert score.controversy_score > 0.7


def test_controversy_zero_when_only_one_polarity():
    mentions = [
        _mention(f"p{i}", sentiment=Sentiment.POSITIVE, reasoning=True)
        for i in range(5)
    ]
    score = compute_forum_score_for_component("cpu_x", mentions, now=NOW)
    assert score.controversy_score == 0.0


def test_controversy_penalty_lowers_final_score_vs_unanimous():
    # Same number of comments, same recency/reasoning, but split vs unanimous.
    unanimous = [
        _mention(f"p{i}", sentiment=Sentiment.POSITIVE, reasoning=True)
        for i in range(6)
    ]
    split = [
        _mention(f"p{i}", sentiment=Sentiment.POSITIVE, reasoning=True) for i in range(3)
    ] + [
        _mention(f"q{i}", sentiment=Sentiment.NEGATIVE, reasoning=True) for i in range(3)
    ]
    s_unan = compute_forum_score_for_component("a", unanimous, now=NOW)
    s_split = compute_forum_score_for_component("b", split, now=NOW)
    assert s_unan.final_forum_score > s_split.final_forum_score


# ---------------------------------------------------------------------------
# 17: evidence_count == 0 → final_forum_score = 0.5
# ---------------------------------------------------------------------------

def test_empty_mentions_yields_neutral_final_score():
    score = compute_forum_score_for_component("cpu_x", [], now=NOW)
    assert score.evidence_count == 0
    assert score.final_forum_score == 0.5
    assert score.positive_score == 0.0
    assert score.negative_score == 0.0


# ---------------------------------------------------------------------------
# 18 & 19: recompute writes to DB, repeatable, no duplicates
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded_repo(tmp_path):
    db_path = tmp_path / "rv.db"
    seed_db(db_path)
    r = Repository(db_path)
    yield r
    r.close()


def _add_post_with_comments(
    repo: Repository,
    post_id: str,
    comments_data: list[tuple[str, CommentType]],
    *,
    posted_at: datetime,
) -> ForumPost:
    post = ForumPost(
        id=post_id,
        source="ptt",
        board="PC_Shopping",
        author="user",
        title=f"[菜單] test {post_id}",
        posted_at=posted_at,
        body_text="dummy",
        url=f"https://www.ptt.cc/bbs/PC_Shopping/{post_id}.html",
        parse_status=ParseStatus.PARSED,
    )
    repo.upsert_forum_post(post)
    for i, (text, ct) in enumerate(comments_data):
        repo.upsert_forum_comment(
            ForumComment(
                id=f"{post_id}:c{i}",
                post_id=post_id,
                author=f"u{i}",
                commented_at=posted_at + timedelta(minutes=i),
                text=text,
                comment_type=ct,
            )
        )
    return post


def test_recompute_writes_to_forum_scores_table(seeded_repo):
    posted_at = NOW - timedelta(days=2)
    _add_post_with_comments(
        seeded_repo,
        "M.1.A.AAA",
        [
            ("推 R5 7500F 因為 CP 高", CommentType.PUSH),
            ("R5 7500F 散熱不錯", CommentType.PUSH),
        ],
        posted_at=posted_at,
    )

    aliases = {"R5 7500F": "cpu_amd_ryzen_5_7500f"}
    n = recompute_forum_scores(seeded_repo, alias_dict=aliases, now=NOW)
    assert n >= 1
    fetched = seeded_repo.get_forum_score_by_component_id("cpu_amd_ryzen_5_7500f")
    assert fetched is not None
    assert fetched.evidence_count == 1  # one distinct post
    assert fetched.positive_score > 0.0
    assert fetched.final_forum_score > 0.5  # positive bias


def test_recompute_is_idempotent(seeded_repo):
    posted_at = NOW - timedelta(days=2)
    _add_post_with_comments(
        seeded_repo,
        "M.1.A.AAA",
        [("推 R5 7500F 因為 CP 高", CommentType.PUSH)],
        posted_at=posted_at,
    )
    aliases = {"R5 7500F": "cpu_amd_ryzen_5_7500f"}

    n1 = recompute_forum_scores(seeded_repo, alias_dict=aliases, now=NOW)
    rows1 = len(seeded_repo.list_forum_scores())
    n2 = recompute_forum_scores(seeded_repo, alias_dict=aliases, now=NOW)
    rows2 = len(seeded_repo.list_forum_scores())
    assert n1 == n2 == rows1 == rows2


def test_recompute_attributes_mentions_to_correct_components(seeded_repo):
    posted_at = NOW - timedelta(days=3)
    _add_post_with_comments(
        seeded_repo,
        "M.1.A.AAA",
        [
            ("推 R5 7500F 因為效能不錯", CommentType.PUSH),
            ("RTX 4070 散熱不錯", CommentType.PUSH),
            ("推", CommentType.PUSH),  # no specific mention — ignored
        ],
        posted_at=posted_at,
    )
    aliases = {
        "R5 7500F": "cpu_amd_ryzen_5_7500f",
        "RTX 4070": "gpu_nvidia_rtx_4070",
    }
    recompute_forum_scores(seeded_repo, alias_dict=aliases, now=NOW)
    cpu_score = seeded_repo.get_forum_score_by_component_id("cpu_amd_ryzen_5_7500f")
    gpu_score = seeded_repo.get_forum_score_by_component_id("gpu_nvidia_rtx_4070")
    assert cpu_score is not None
    assert gpu_score is not None
    # An unmentioned component has no row.
    assert seeded_repo.get_forum_score_by_component_id("cpu_amd_ryzen_5_8500g") is None


# ---------------------------------------------------------------------------
# 20: Researcher consumes the persisted ForumScore
# ---------------------------------------------------------------------------

def test_researcher_uses_persisted_forum_score(seeded_repo):
    from pc_agent.agents.researcher import research
    from pc_agent.models.enums import Usage
    from pc_agent.models.requirement import UserRequirement

    posted_at = NOW - timedelta(days=2)
    _add_post_with_comments(
        seeded_repo,
        "M.1.A.AAA",
        [
            ("推 R5 7500F 因為 CP 高", CommentType.PUSH),
            ("R5 7500F 散熱不錯", CommentType.PUSH),
            ("R5 7500F 推爆", CommentType.PUSH),
        ],
        posted_at=posted_at,
    )
    aliases = {"R5 7500F": "cpu_amd_ryzen_5_7500f"}

    # Baseline: no ForumScore yet → Researcher sees neutral 0.5 for forum_score.
    req = UserRequirement(budget_twd=50_000, usage=Usage.GAMING, raw_input="x")
    pool_before = research(req, seeded_repo)
    target_before = next(
        sc for sc in pool_before[ComponentType.CPU]
        if sc.component.id == "cpu_amd_ryzen_5_7500f"
    )
    assert target_before.forum_score == 0.5

    # After recompute, the same component should reflect a positive forum_score.
    recompute_forum_scores(seeded_repo, alias_dict=aliases, now=NOW)
    pool_after = research(req, seeded_repo)
    target_after = next(
        sc for sc in pool_after[ComponentType.CPU]
        if sc.component.id == "cpu_amd_ryzen_5_7500f"
    )
    assert target_after.forum_score > 0.5
    # The other CPUs (unmentioned) remain at 0.5.
    other_cpu = next(
        sc for sc in pool_after[ComponentType.CPU]
        if sc.component.id != "cpu_amd_ryzen_5_7500f"
    )
    assert other_cpu.forum_score == 0.5


# ---------------------------------------------------------------------------
# 21: Import hygiene
# ---------------------------------------------------------------------------

def test_reviewer_package_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.builder",
        "pc_agent.compatibility",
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
    files: list[Path] = list(Path(reviewer_pkg.__file__).parent.glob("*.py"))
    # Also scan agents/reviewer.py specifically.
    files.append(Path(agents_pkg.__file__).parent / "reviewer.py")

    offenders: list[str] = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
