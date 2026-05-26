"""Reviewer Agent — high-level orchestration for ForumScore computation.

Reads forum_posts / forum_comments / extracted_builds via the repository,
runs the pure analyzers in `pc_agent.reviewer`, and upserts ForumScore
rows. No LLM, no network. Does not import builder/compatibility/scoring/
crawler/parser modules.

Repeated runs are idempotent — `upsert_forum_score` overwrites on
component_id, and components with zero mentions are skipped (the scoring
layer falls back to a neutral 0.5 when no ForumScore row exists).
"""

from __future__ import annotations

from datetime import datetime, timezone

from pc_agent.db.repository import Repository
from pc_agent.models.scoring import ForumScore
from pc_agent.reviewer.comment_analysis import (
    CommentMention,
    analyze_sentiment,
    detect_mentions,
    has_reasoning,
    is_subjective,
)
from pc_agent.reviewer.forum_score import compute_forum_score_for_component


def recompute_forum_scores(
    repo: Repository,
    *,
    alias_dict: dict[str, str] | None = None,
    now: datetime | None = None,
) -> int:
    """Recompute ForumScore for every component that has at least one
    mentioning comment, persist via `upsert_forum_score`, and return the
    number of rows upserted.

    Args:
        repo:        Live Repository.
        alias_dict:  Optional pre-loaded alias table. Without it, mentions
                     are detected from component.model / component.aliases only.
        now:         Override the wall-clock for deterministic tests. Defaults
                     to UTC now.
    """
    now = now or datetime.now(timezone.utc)
    components = repo.list_components()
    alias_table = dict(alias_dict or {})

    mentions_by_cid: dict[str, list[CommentMention]] = {}

    for post in repo.list_forum_posts():
        comments = repo.list_comments_by_post_id(post.id)
        if not comments:
            continue
        builds = repo.list_extracted_builds_by_post_id(post.id)
        # Merge build items so the parser's raw_text → component_id mappings
        # become per-post aliases for mention detection.
        build_items: dict = {}
        for build in builds:
            for ctype, item in build.items.items():
                build_items.setdefault(ctype, item)

        for comment in comments:
            mentioned = detect_mentions(
                comment.text,
                components=components,
                alias_dict=alias_table,
                build_items=build_items,
            )
            if not mentioned:
                continue

            sentiment = analyze_sentiment(comment.text, comment.comment_type)
            reasoning = has_reasoning(comment.text)
            subjective = is_subjective(comment.text)

            mention = CommentMention(
                post_id=post.id,
                comment_id=comment.id,
                when=comment.commented_at,
                sentiment=sentiment,
                has_reasoning=reasoning,
                subjective=subjective,
            )
            for cid in mentioned:
                mentions_by_cid.setdefault(cid, []).append(mention)

    upserts = 0
    for component in components:
        mentions = mentions_by_cid.get(component.id, [])
        if not mentions:
            continue
        score: ForumScore = compute_forum_score_for_component(
            component.id, mentions, now=now
        )
        repo.upsert_forum_score(score)
        upserts += 1
    return upserts


__all__ = ["recompute_forum_scores"]
