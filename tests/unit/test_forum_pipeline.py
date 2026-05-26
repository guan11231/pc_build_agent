"""Unit tests for the forum data pipeline (crawler → parser → reviewer).

All tests use a `FakeCrawler` that returns canned ForumPosts — they never
hit real PTT. The orchestrator / recommend path must not import this
module, which is also asserted via static import scan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import pc_agent.forum_pipeline as forum_pipeline_pkg
import pc_agent.orchestrator as orchestrator_pkg
from pc_agent.crawler import CrawlerError
from pc_agent.db import Repository, seed_db
from pc_agent.forum_pipeline import MAX_PAGES, PipelineReport, update_forum_data
from pc_agent.models.enums import CommentType, ParseStatus
from pc_agent.models.forum import ForumComment, ForumPost

NOW = datetime(2024, 5, 1, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# FakeCrawler
# ---------------------------------------------------------------------------

@dataclass
class _CannedArticle:
    url: str
    post: ForumPost
    comments: list[ForumComment]


@dataclass
class FakeCrawler:
    """Implements CrawlerLike for tests. Never touches the network."""

    articles: list[_CannedArticle] = field(default_factory=list)
    list_error: Exception | None = None
    fetch_errors: dict[str, Exception] = field(default_factory=dict)
    list_calls: int = 0
    fetch_calls: list[str] = field(default_factory=list)

    def list_recent_articles(self, *, pages: int) -> list[dict]:
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return [
            {
                "url": a.url,
                "title": a.post.title,
                "author": a.post.author,
                "date_text": "04/27",
            }
            for a in self.articles[: pages * 20]
        ]

    def fetch_article(self, url: str) -> tuple[ForumPost, list[ForumComment]]:
        self.fetch_calls.append(url)
        if url in self.fetch_errors:
            raise self.fetch_errors[url]
        for a in self.articles:
            if a.url == url:
                return a.post, list(a.comments)
        raise CrawlerError(f"FakeCrawler: unknown url {url}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_post(post_id: str, body: str, title: str = "[菜單] test") -> ForumPost:
    return ForumPost(
        id=post_id,
        source="ptt",
        board="PC_Shopping",
        author="user01",
        title=title,
        posted_at=NOW - timedelta(days=2),
        body_text=body,
        url=f"https://www.ptt.cc/bbs/PC_Shopping/{post_id}.html",
    )


def _make_comment(post_id: str, idx: int, text: str, ctype: CommentType) -> ForumComment:
    return ForumComment(
        id=f"{post_id}:c{idx}",
        post_id=post_id,
        author=f"u{idx}",
        commented_at=NOW - timedelta(days=2) + timedelta(minutes=idx),
        text=text,
        comment_type=ctype,
    )


def _canned(post_id: str, body: str, comments_data: list[tuple[str, CommentType]] | None = None) -> _CannedArticle:
    post = _make_post(post_id, body)
    comments = [
        _make_comment(post_id, i, text, ct)
        for i, (text, ct) in enumerate(comments_data or [])
    ]
    return _CannedArticle(url=post.url, post=post, comments=comments)


@pytest.fixture()
def repo(tmp_path):
    db = tmp_path / "fp.db"
    seed_db(db)
    r = Repository(db)
    yield r
    r.close()


# ---------------------------------------------------------------------------
# 1. Two articles → two posts persisted
# ---------------------------------------------------------------------------

def test_two_articles_persist_two_forum_posts(repo):
    crawler = FakeCrawler(
        articles=[
            _canned("M.1.A.AAA", "CPU: Intel Core i5-14400F\n"),
            _canned("M.2.A.BBB", "GPU: RTX 4070\n"),
        ]
    )
    report = update_forum_data(repo, crawler=crawler, now=NOW)
    assert report.fetched_article_count == 2
    assert report.stored_post_count == 2
    assert len(repo.list_forum_posts()) == 2


# ---------------------------------------------------------------------------
# 2. Comments are persisted
# ---------------------------------------------------------------------------

def test_comments_are_persisted(repo):
    crawler = FakeCrawler(
        articles=[
            _canned(
                "M.1.A.AAA",
                "CPU: Intel Core i5-14400F\nGPU: RTX 4070",
                comments_data=[
                    ("推 i5-14400F 不錯", CommentType.PUSH),
                    ("推 RTX 4070 香", CommentType.PUSH),
                ],
            ),
        ]
    )
    report = update_forum_data(repo, crawler=crawler, now=NOW)
    assert report.stored_comment_count == 2
    assert len(repo.list_comments_by_post_id("M.1.A.AAA")) == 2


# ---------------------------------------------------------------------------
# 3. Parser produces extracted_builds
# ---------------------------------------------------------------------------

def test_parser_produces_extracted_builds(repo):
    crawler = FakeCrawler(
        articles=[
            _canned(
                "M.1.A.AAA",
                "CPU: Intel Core i5-14400F\nGPU: RTX 4070\nMB: MSI PRO B760-A WiFi\n",
            )
        ]
    )
    from pc_agent.parser import load_alias_dict, DEFAULT_ALIAS_PATH
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)
    report = update_forum_data(repo, crawler=crawler, alias_dict=aliases, now=NOW)

    assert report.parsed_build_count == 1
    builds = repo.list_extracted_builds_by_post_id("M.1.A.AAA")
    assert len(builds) == 1


# ---------------------------------------------------------------------------
# 4. Non-menu posts → no_build
# ---------------------------------------------------------------------------

def test_non_menu_post_marked_no_build(repo):
    crawler = FakeCrawler(
        articles=[_canned("M.1.A.AAA", "這篇純文字討論文，沒有菜單格式。")]
    )
    report = update_forum_data(repo, crawler=crawler, now=NOW)
    assert report.no_build_count == 1
    assert report.parsed_build_count == 0
    post = repo.get_forum_post_by_id("M.1.A.AAA")
    assert post.parse_status is ParseStatus.NO_BUILD


# ---------------------------------------------------------------------------
# 5. Parser failure → failed_count + error
# ---------------------------------------------------------------------------

def test_parse_failure_recorded_to_failed_count_and_errors(repo, monkeypatch):
    """If parse_post raises, the post should still be persisted with
    parse_status=FAILED, the error string captured, and failed_count incremented."""
    crawler = FakeCrawler(
        articles=[_canned("M.1.A.AAA", "CPU: i5-14400F")]
    )

    # Monkey-patch parse_post (as imported into the update module) to raise.
    from pc_agent.forum_pipeline import update as upd_mod

    def boom(post, **kwargs):
        raise RuntimeError("simulated parser failure")

    monkeypatch.setattr(upd_mod, "parse_post", boom)

    report = update_forum_data(repo, crawler=crawler, now=NOW)
    assert report.failed_count == 1
    assert any("simulated parser failure" in e for e in report.errors)
    persisted = repo.get_forum_post_by_id("M.1.A.AAA")
    assert persisted.parse_status is ParseStatus.FAILED


# ---------------------------------------------------------------------------
# 6. recompute_forum_scores runs in non-dry-run mode
# ---------------------------------------------------------------------------

def test_recompute_runs_in_normal_mode(repo):
    crawler = FakeCrawler(
        articles=[
            _canned(
                "M.1.A.AAA",
                "CPU: Intel Core i5-14400F",
                comments_data=[
                    ("推 i5-14400F 不錯", CommentType.PUSH),
                    ("i5-14400F 因為效能好", CommentType.PUSH),
                ],
            )
        ]
    )
    from pc_agent.parser import load_alias_dict, DEFAULT_ALIAS_PATH
    aliases = load_alias_dict(DEFAULT_ALIAS_PATH)

    report = update_forum_data(repo, crawler=crawler, alias_dict=aliases, now=NOW)
    assert report.forum_score_updated_count >= 1
    fs = repo.get_forum_score_by_component_id("cpu_intel_core_i5_14400f")
    assert fs is not None
    assert fs.evidence_count == 1
    assert fs.positive_score > 0.0


# ---------------------------------------------------------------------------
# 7. Dry-run writes nothing
# ---------------------------------------------------------------------------

def test_dry_run_does_not_write_to_db(repo):
    crawler = FakeCrawler(
        articles=[
            _canned(
                "M.1.A.AAA",
                "CPU: Intel Core i5-14400F",
                comments_data=[("推 14400F 不錯", CommentType.PUSH)],
            ),
            _canned("M.2.A.BBB", "GPU: RTX 4070"),
        ]
    )
    report = update_forum_data(repo, crawler=crawler, dry_run=True, now=NOW)
    # The dry-run report still reflects what *would* have happened.
    assert report.dry_run is True
    assert report.stored_post_count == 2
    assert report.stored_comment_count == 1
    assert report.parsed_build_count == 2
    # But the DB is untouched.
    assert repo.list_forum_posts() == []
    assert repo.list_comments_by_post_id("M.1.A.AAA") == []
    assert repo.list_extracted_builds_by_post_id("M.1.A.AAA") == []
    assert repo.list_forum_scores() == []
    # Reviewer was not invoked.
    assert report.forum_score_updated_count == 0


# ---------------------------------------------------------------------------
# 8. pages > MAX_PAGES rejected
# ---------------------------------------------------------------------------

def test_pages_above_max_raises_value_error(repo):
    crawler = FakeCrawler()
    with pytest.raises(ValueError) as exc:
        update_forum_data(repo, crawler=crawler, pages=MAX_PAGES + 1)
    assert str(MAX_PAGES) in str(exc.value)


def test_pages_below_min_raises_value_error(repo):
    crawler = FakeCrawler()
    with pytest.raises(ValueError):
        update_forum_data(repo, crawler=crawler, pages=0)


# ---------------------------------------------------------------------------
# 9. Network errors don't crash; collected to report.errors
# ---------------------------------------------------------------------------

def test_list_error_does_not_crash_returns_report(repo):
    crawler = FakeCrawler(list_error=CrawlerError("simulated outage"))
    report = update_forum_data(repo, crawler=crawler, now=NOW)
    assert report.fetched_article_count == 0
    assert any("simulated outage" in e for e in report.errors)
    # Nothing fetched, nothing stored.
    assert report.stored_post_count == 0


def test_per_article_fetch_error_continues_pipeline(repo):
    crawler = FakeCrawler(
        articles=[
            _canned("M.1.A.AAA", "CPU: i5-14400F"),
            _canned("M.2.A.BBB", "GPU: RTX 4070"),
        ],
        fetch_errors={
            "https://www.ptt.cc/bbs/PC_Shopping/M.1.A.AAA.html": CrawlerError("flaky"),
        },
    )
    report = update_forum_data(repo, crawler=crawler, now=NOW)
    # One article succeeded; the failed one is recorded as an error.
    assert report.fetched_article_count == 2
    assert report.stored_post_count == 1
    assert any("flaky" in e for e in report.errors)


# ---------------------------------------------------------------------------
# 10. PipelineReport counts are accurate
# ---------------------------------------------------------------------------

def test_pipeline_report_counts_are_accurate(repo):
    crawler = FakeCrawler(
        articles=[
            _canned("M.1.A.AAA", "CPU: Intel Core i5-14400F", comments_data=[
                ("推 因為 CP 高", CommentType.PUSH),
                ("散熱不錯", CommentType.PUSH),
            ]),
            _canned("M.2.A.BBB", "GPU: RTX 4070", comments_data=[("推", CommentType.PUSH)]),
            _canned("M.3.A.CCC", "純討論文"),
        ]
    )
    from pc_agent.parser import DEFAULT_ALIAS_PATH, load_alias_dict
    report = update_forum_data(
        repo,
        crawler=crawler,
        alias_dict=load_alias_dict(DEFAULT_ALIAS_PATH),
        now=NOW,
    )
    assert report.fetched_article_count == 3
    assert report.stored_post_count == 3
    assert report.stored_comment_count == 3
    assert report.parsed_build_count == 2
    assert report.no_build_count == 1
    assert report.failed_count == 0
    assert report.skipped_count == 0
    assert isinstance(report.errors, list)


# ---------------------------------------------------------------------------
# Dedup: re-running skips already-stored articles
# ---------------------------------------------------------------------------

def test_already_stored_articles_are_skipped(repo):
    crawler = FakeCrawler(articles=[_canned("M.1.A.AAA", "CPU: i5-14400F")])
    update_forum_data(repo, crawler=crawler, now=NOW)
    # Re-run with the same article list.
    report = update_forum_data(repo, crawler=crawler, now=NOW)
    assert report.skipped_count == 1
    assert report.stored_post_count == 0
    # Only one fetch the first time; second time the crawler still listed but
    # we skipped the fetch because the post already exists.
    assert crawler.fetch_calls.count(
        "https://www.ptt.cc/bbs/PC_Shopping/M.1.A.AAA.html"
    ) == 1


# ---------------------------------------------------------------------------
# 11. Script function callable with fake DB
# ---------------------------------------------------------------------------

def test_script_main_function_callable(tmp_path, monkeypatch):
    """Smoke-test the CLI entry point. We monkey-patch PttCrawler so the
    script never tries a real network call."""
    db_path = tmp_path / "x.db"
    seed_db(db_path)

    # Patch PttCrawler() used INSIDE update.update_forum_data to a fake.
    from pc_agent.forum_pipeline import update as upd_mod

    fake = FakeCrawler(articles=[_canned("M.1.A.AAA", "CPU: i5-14400F")])
    monkeypatch.setattr(upd_mod, "PttCrawler", lambda *a, **kw: fake)

    # Import and invoke main().
    script_path = Path(__file__).resolve().parent.parent.parent / "scripts" / "update_forum_data.py"
    import importlib.util
    spec = importlib.util.spec_from_file_location("update_forum_data_script", script_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    rc = mod.main([
        "--db", str(db_path),
        "--pages", "1",
        "--dry-run",  # don't actually persist
    ])
    assert rc == 0


# ---------------------------------------------------------------------------
# 12. Import hygiene
# ---------------------------------------------------------------------------

def test_forum_pipeline_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.builder",
        "pc_agent.scoring",
        "pc_agent.compatibility",
        "pc_agent.llm",
        "pc_agent.background",
        "anthropic",
        "openai",
        "hermes",
    )
    pkg_dir = Path(forum_pipeline_pkg.__file__).parent
    offenders: list[str] = []
    for f in pkg_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# 13. Orchestrator / recommend path does NOT import forum_pipeline
# ---------------------------------------------------------------------------

def test_orchestrator_does_not_import_forum_pipeline():
    """The crawler is never on the recommendation path. Recompute /
    update lives in scripts + forum_pipeline; the orchestrator must
    have no dependency on it."""
    orchestrator_dir = Path(orchestrator_pkg.__file__).parent
    offenders: list[str] = []
    for f in orchestrator_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        if "pc_agent.forum_pipeline" in text:
            offenders.append(f"{f.name} imports pc_agent.forum_pipeline")
    assert not offenders, offenders


def test_cli_main_does_not_import_forum_pipeline():
    cli_main = Path(__file__).resolve().parent.parent.parent / "src" / "pc_agent" / "cli" / "main.py"
    text = cli_main.read_text(encoding="utf-8")
    assert "pc_agent.forum_pipeline" not in text


def test_agents_explainer_researcher_do_not_import_forum_pipeline():
    import pc_agent.agents as agents_pkg
    agents_dir = Path(agents_pkg.__file__).parent
    for fname in ("explainer.py", "researcher.py"):
        text = (agents_dir / fname).read_text(encoding="utf-8")
        assert "pc_agent.forum_pipeline" not in text, f"{fname} imports forum_pipeline"
