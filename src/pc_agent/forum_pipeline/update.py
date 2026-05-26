"""End-to-end forum data update pipeline.

  crawler.list_recent_articles → dedupe → crawler.fetch_article
  → parser.parse_post → persist forum_posts / forum_comments /
    extracted_builds → reviewer.recompute_forum_scores

Constraints (all enforced or asserted in tests):
  * Pipeline is NOT in the recommendation path. Orchestrator / CLI
    recommend do not import this module.
  * Pages clamp: pages must be in [1, MAX_PAGES] to keep MVP polite.
  * Network errors do not crash the pipeline — they accumulate in
    PipelineReport.errors and we move on to the next article.
  * Dry-run still fetches and parses (so the report estimates accurately)
    but writes nothing to SQLite and skips the forum-score recompute.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.agents.reviewer import recompute_forum_scores
from pc_agent.crawler import CrawlerError, PttCrawler
from pc_agent.db.repository import Repository
from pc_agent.models.enums import ParseStatus
from pc_agent.models.forum import ExtractedBuild, ForumComment, ForumPost
from pc_agent.parser import parse_post

# Safety limits — both edges enforced. Update with care.
MIN_PAGES: int = 1
MAX_PAGES: int = 5

_PTT_ID_RE = re.compile(r"M\.\d+\.A\.[0-9A-F]+")


def _extract_article_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    m = _PTT_ID_RE.search(url)
    return m.group(0) if m else None


# ---------------------------------------------------------------------------
# Pipeline report
# ---------------------------------------------------------------------------

class PipelineReport(BaseModel):
    """Summary of a single update run. Serialisable for logging / CLI output."""

    model_config = ConfigDict(extra="forbid")

    fetched_article_count: int = 0
    stored_post_count: int = 0
    stored_comment_count: int = 0
    parsed_build_count: int = 0
    no_build_count: int = 0
    failed_count: int = 0
    forum_score_updated_count: int = 0
    skipped_count: int = 0
    errors: list[str] = Field(default_factory=list)
    dry_run: bool = False


# ---------------------------------------------------------------------------
# Crawler protocol — formalises the duck-type used by tests
# ---------------------------------------------------------------------------

class CrawlerLike(Protocol):
    """Minimal crawler interface the pipeline depends on. Real PttCrawler
    matches this implicitly; tests construct fake objects with the same
    surface to avoid hitting the network."""

    def list_recent_articles(self, *, pages: int) -> list[dict]: ...
    def fetch_article(self, url: str) -> tuple[ForumPost, list[ForumComment]]: ...


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def update_forum_data(
    repo: Repository,
    *,
    pages: int = 1,
    alias_dict: dict[str, str] | None = None,
    dry_run: bool = False,
    crawler: CrawlerLike | None = None,
    now: datetime | None = None,
) -> PipelineReport:
    """Run the crawl → parse → review pipeline.

    Args:
        repo:        Live Repository. Schema is ensured via idempotent
                     `repo.initialize()` at the start of the run.
        pages:       Number of PTT index pages to walk (1..MAX_PAGES).
        alias_dict:  Optional alias table (data/alias_dict.yaml). When
                     omitted, only component.model / component.aliases
                     are used for parser L2 and mention detection.
        dry_run:     Skip every DB write and skip recompute_forum_scores.
        crawler:     Optional injectable crawler. Defaults to PttCrawler().
                     Tests pass a fake to avoid real network requests.
        now:         Override "now" passed to the reviewer recompute.

    Returns:
        PipelineReport with per-stage counts and any accumulated errors.

    Raises:
        ValueError: pages outside [MIN_PAGES, MAX_PAGES].
    """
    if pages < MIN_PAGES:
        raise ValueError(f"pages must be >= {MIN_PAGES}, got {pages}")
    if pages > MAX_PAGES:
        raise ValueError(
            f"pages must be <= {MAX_PAGES} for MVP safety (avoid heavy PTT load); got {pages}"
        )

    # Ensure schema exists; idempotent (uses CREATE TABLE IF NOT EXISTS).
    repo.initialize()

    crawler = crawler if crawler is not None else PttCrawler()
    alias_table = dict(alias_dict or {})
    report = PipelineReport(dry_run=dry_run)

    # ---- Step 1: list articles ----------------------------------------
    try:
        entries = crawler.list_recent_articles(pages=pages)
    except CrawlerError as exc:
        report.errors.append(f"list_recent_articles failed: {exc}")
        return report
    except Exception as exc:  # noqa: BLE001 — defensive: anything weird becomes an error
        report.errors.append(f"list_recent_articles raised unexpected {type(exc).__name__}: {exc}")
        return report

    report.fetched_article_count = len(entries)

    # ---- Step 2: fetch + parse each article ---------------------------
    components = repo.list_components()
    components_map = {c.id: c for c in components}
    parsed: list[tuple[ForumPost, list[ForumComment], ExtractedBuild | None, Exception | None]] = []

    for entry in entries:
        url = entry.get("url") if isinstance(entry, dict) else None
        if not url:
            report.errors.append(f"entry missing url: {entry}")
            continue

        # Dedupe: if we already have this post, skip the fetch.
        existing_id = _extract_article_id_from_url(url)
        if existing_id is not None and repo.get_forum_post_by_id(existing_id) is not None:
            report.skipped_count += 1
            continue

        try:
            post, comments = crawler.fetch_article(url)
        except CrawlerError as exc:
            report.errors.append(f"fetch_article {url} failed: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001
            report.errors.append(
                f"fetch_article {url} raised unexpected {type(exc).__name__}: {exc}"
            )
            continue

        parse_error: Exception | None = None
        build: ExtractedBuild | None = None
        try:
            build = parse_post(post, alias_dict=alias_table, components=components_map)
        except Exception as exc:  # noqa: BLE001
            parse_error = exc
            report.errors.append(f"parse_post {post.id} failed: {exc}")

        parsed.append((post, comments, build, parse_error))

    # ---- Step 3: persist ---------------------------------------------
    for post, comments, build, parse_error in parsed:
        # Decide the parse_status this post should land on.
        if parse_error is not None:
            final_status = ParseStatus.FAILED
            final_bucket = "failed"
        elif build is not None and build.items:
            final_status = ParseStatus.PARSED
            final_bucket = "parsed"
        else:
            final_status = ParseStatus.NO_BUILD
            final_bucket = "no_build"

        if dry_run:
            # Estimate counts; do not touch the DB.
            report.stored_post_count += 1
            report.stored_comment_count += len(comments)
            if final_bucket == "failed":
                report.failed_count += 1
            elif final_bucket == "parsed":
                report.parsed_build_count += 1
            else:
                report.no_build_count += 1
            continue

        try:
            persisted_post = post.model_copy(update={"parse_status": final_status})
            repo.upsert_forum_post(persisted_post)
            report.stored_post_count += 1

            for comment in comments:
                try:
                    repo.upsert_forum_comment(comment)
                    report.stored_comment_count += 1
                except sqlite3.IntegrityError as exc:
                    report.errors.append(f"comment {comment.id} integrity error: {exc}")

            if build is not None and build.items:
                repo.upsert_extracted_build(build)

            if final_bucket == "failed":
                report.failed_count += 1
            elif final_bucket == "parsed":
                report.parsed_build_count += 1
            else:
                report.no_build_count += 1
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"persist {post.id} failed: {exc}")
            report.failed_count += 1

    # ---- Step 4: recompute forum scores ------------------------------
    if not dry_run:
        try:
            n = recompute_forum_scores(repo, alias_dict=alias_table, now=now)
            report.forum_score_updated_count = n
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"recompute_forum_scores failed: {exc}")

    return report


__all__ = [
    "MAX_PAGES",
    "MIN_PAGES",
    "CrawlerLike",
    "PipelineReport",
    "update_forum_data",
]
