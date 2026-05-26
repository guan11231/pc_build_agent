"""Parser pipeline: ForumPost → ExtractedBuild.

  L1 regex extraction  → raw items with prices but no component_ids
  L2 alias normalisation → component_ids attached where possible
  Schema validation     → parse_status updated on the post

LLM fallback (L3) is intentionally not wired in this milestone.
"""

from __future__ import annotations

from pc_agent.db.repository import Repository
from pc_agent.models.component import Component
from pc_agent.models.enums import ExtractedBy, ParseStatus
from pc_agent.models.forum import ExtractedBuild, ForumPost
from pc_agent.parser.alias_normalizer import normalize_items
from pc_agent.parser.regex_parser import extract_items_from_body


def parse_post(
    post: ForumPost,
    *,
    alias_dict: dict[str, str],
    components: dict[str, Component] | None = None,
) -> ExtractedBuild:
    """Run L1 + L2 on a single ForumPost. Always returns an ExtractedBuild;
    `items` may be empty if the post wasn't a menu post. `schema_valid` is
    True when at least one category was extracted."""
    items = extract_items_from_body(post.body_text)
    items = normalize_items(items, alias_dict=alias_dict, components=components)

    return ExtractedBuild(
        id=f"eb:{post.id}",
        post_id=post.id,
        budget_twd=None,    # MVP doesn't extract budget from forum body
        usage_label=None,
        items=items,
        extracted_by=ExtractedBy.REGEX,
        schema_valid=len(items) > 0,
    )


def pipeline_process(
    post: ForumPost,
    repo: Repository,
    *,
    alias_dict: dict[str, str],
    components: dict[str, Component] | None = None,
) -> ExtractedBuild | None:
    """End-to-end with persistence: run parse_post, write ExtractedBuild,
    update the post's parse_status, and return the build (or None when no
    items could be extracted)."""
    try:
        build = parse_post(post, alias_dict=alias_dict, components=components)
    except Exception:  # noqa: BLE001 — parser must never crash a batch
        repo.upsert_forum_post(post.model_copy(update={"parse_status": ParseStatus.FAILED}))
        return None

    if not build.items:
        repo.upsert_forum_post(post.model_copy(update={"parse_status": ParseStatus.NO_BUILD}))
        return None

    repo.upsert_extracted_build(build)
    repo.upsert_forum_post(post.model_copy(update={"parse_status": ParseStatus.PARSED}))
    return build
