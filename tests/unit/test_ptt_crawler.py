"""Unit tests for the PTT crawler.

All tests use either fixture HTML strings or an injected `fetcher` callable;
they never hit the real PTT site.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import pc_agent.crawler as crawler_pkg
from pc_agent.crawler import CrawlerError, PTT_BASE_URL, PttCrawler
from pc_agent.models.enums import CommentType


# ---------------------------------------------------------------------------
# Fixture HTML — stripped-down approximations of real PTT pages.
# ---------------------------------------------------------------------------

FIXTURE_LIST_HTML = """\
<html><body>
<div class="r-list-container">
  <div class="r-ent">
    <div class="nrec"><span class="hl f3">10</span></div>
    <div class="title">
      <a href="/bbs/PC_Shopping/M.1714198425.A.B7C.html">[菜單] 50k 遊戲機</a>
    </div>
    <div class="meta">
      <div class="date">04/27</div>
      <div class="author">user01</div>
    </div>
  </div>
  <div class="r-ent">
    <div class="title">
      <a href="/bbs/PC_Shopping/M.1714198426.A.C8D.html">[請益] 30k 文書機</a>
    </div>
    <div class="meta">
      <div class="date">04/28</div>
      <div class="author">user02</div>
    </div>
  </div>
  <div class="r-ent">
    <!-- Deleted post: title text but no anchor. Must be skipped. -->
    <div class="title">(本文已被刪除) [user03]</div>
    <div class="meta">
      <div class="date">04/26</div>
      <div class="author">-</div>
    </div>
  </div>
</div>
<div class="btn-group btn-group-paging">
  <a class="btn wide" href="/bbs/PC_Shopping/index9000.html">‹ 上頁</a>
</div>
</body></html>
"""

FIXTURE_ARTICLE_HTML = """\
<html><body>
<div id="main-content">
<div class="article-metaline">
  <span class="article-meta-tag">作者</span>
  <span class="article-meta-value">user01 (User One)</span>
</div>
<div class="article-metaline-right">
  <span class="article-meta-tag">看板</span>
  <span class="article-meta-value">PC_Shopping</span>
</div>
<div class="article-metaline">
  <span class="article-meta-tag">標題</span>
  <span class="article-meta-value">[菜單] 50k 遊戲機</span>
</div>
<div class="article-metaline">
  <span class="article-meta-tag">時間</span>
  <span class="article-meta-value">Sat Apr 27 12:34:56 2024</span>
</div>

預算 50k，主要打遊戲

CPU: Intel Core i5-14400F - 6200
GPU: RTX 4070 - 18000
MB: MSI PRO B760-A WiFi - 4200
RAM: Kingston FURY 32GB DDR5-6000 - 3200
SSD: Samsung 980 1TB - 2300
PSU: Seasonic Focus GX-650 - 2500
CASE: Phanteks Eclipse P400A - 2500
COOLER: Stock cooler

謝謝指教!

<span class="f2">※ 發信站: 批踢踢實業坊(ptt.cc)</span>
<div class="push">
  <span class="push-tag">推 </span>
  <span class="push-userid">user02</span>
  <span class="push-content">: 7500F 比較香</span>
  <span class="push-ipdatetime"> 1.2.3.4 04/27 13:00</span>
</div>
<div class="push">
  <span class="push-tag">噓 </span>
  <span class="push-userid">user03</span>
  <span class="push-content">: B760 太陽春</span>
  <span class="push-ipdatetime"> 5.6.7.8 04/27 14:30</span>
</div>
<div class="push">
  <span class="push-tag">→ </span>
  <span class="push-userid">user04</span>
  <span class="push-content">: PSU 650W 夠用了</span>
  <span class="push-ipdatetime"> 9.0.1.2 04/27 15:00</span>
</div>
</div>
</body></html>
"""

ARTICLE_URL = "https://www.ptt.cc/bbs/PC_Shopping/M.1714198425.A.B7C.html"


# ---------------------------------------------------------------------------
# Article list parsing
# ---------------------------------------------------------------------------

def test_parse_article_list_extracts_urls_and_titles():
    entries = PttCrawler.parse_article_list_html(FIXTURE_LIST_HTML)
    # Two real entries; deleted post is skipped (no <a>).
    assert len(entries) == 2
    assert entries[0]["url"] == f"{PTT_BASE_URL}/bbs/PC_Shopping/M.1714198425.A.B7C.html"
    assert entries[0]["title"] == "[菜單] 50k 遊戲機"
    assert entries[0]["author"] == "user01"
    assert entries[1]["title"].startswith("[請益]")


def test_parse_article_list_includes_date_text():
    entries = PttCrawler.parse_article_list_html(FIXTURE_LIST_HTML)
    # date_text is preserved as the raw MM/DD string PTT shows on the index.
    assert entries[0]["date_text"] == "04/27"
    assert entries[1]["date_text"] == "04/28"


def test_parse_article_list_date_text_is_none_when_meta_missing():
    html = """<html><body>
    <div class="r-ent">
      <div class="title"><a href="/bbs/X/M.1.A.A.html">[t]</a></div>
    </div>
    </body></html>"""
    entries = PttCrawler.parse_article_list_html(html)
    assert entries[0]["date_text"] is None
    assert entries[0]["author"] is None


def test_parse_article_list_returns_empty_for_unrelated_html():
    assert PttCrawler.parse_article_list_html("<html><body><p>nothing</p></body></html>") == []


# ---------------------------------------------------------------------------
# Article page parsing — metadata, body, comments
# ---------------------------------------------------------------------------

def test_parse_article_extracts_metadata():
    post, _comments = PttCrawler.parse_article_html(FIXTURE_ARTICLE_HTML, url=ARTICLE_URL)
    assert post.id == "M.1714198425.A.B7C"
    assert post.source == "ptt"
    assert post.board == "PC_Shopping"
    assert post.author == "user01"
    assert post.title.startswith("[菜單]")
    assert post.posted_at.year == 2024
    assert post.posted_at.month == 4
    assert post.posted_at.day == 27
    assert post.url == ARTICLE_URL


def test_parse_article_body_contains_menu_lines_and_excludes_pushes():
    post, _ = PttCrawler.parse_article_html(FIXTURE_ARTICLE_HTML, url=ARTICLE_URL)
    assert "CPU: Intel Core i5-14400F" in post.body_text
    assert "GPU: RTX 4070" in post.body_text
    # Push-comment text and footer span must NOT leak into body_text.
    assert "7500F 比較香" not in post.body_text
    assert "發信站" not in post.body_text


def test_parse_article_extracts_three_comments():
    _, comments = PttCrawler.parse_article_html(FIXTURE_ARTICLE_HTML, url=ARTICLE_URL)
    assert [c.author for c in comments] == ["user02", "user03", "user04"]
    assert comments[0].comment_type is CommentType.PUSH
    assert "7500F" in comments[0].text
    assert comments[1].comment_type is CommentType.BOO
    assert comments[2].comment_type is CommentType.ARROW
    # commented_at year inherited from posted_at.
    assert all(c.commented_at.year == 2024 for c in comments)
    # IDs must be unique.
    assert len({c.id for c in comments}) == 3


def test_parse_article_raises_when_main_content_missing():
    with pytest.raises(CrawlerError):
        PttCrawler.parse_article_html("<html><body>no main</body></html>", url=ARTICLE_URL)


def test_parse_article_raises_when_date_unparseable():
    bad = FIXTURE_ARTICLE_HTML.replace(
        "Sat Apr 27 12:34:56 2024", "not a real date"
    )
    with pytest.raises(CrawlerError):
        PttCrawler.parse_article_html(bad, url=ARTICLE_URL)


# ---------------------------------------------------------------------------
# over18 cookie
# ---------------------------------------------------------------------------

def test_crawler_sets_over18_cookie_in_default_request():
    c = PttCrawler()
    req = c._build_request("https://www.ptt.cc/bbs/PC_Shopping/index.html")
    cookie = req.get_header("Cookie")
    assert cookie is not None
    assert "over18=1" in cookie


def test_crawler_default_request_sets_custom_user_agent():
    c = PttCrawler()
    req = c._build_request("https://www.ptt.cc/bbs/PC_Shopping/index.html")
    ua = req.get_header("User-agent")
    assert ua is not None
    assert "pc-agent" in ua.lower()


# ---------------------------------------------------------------------------
# Injected fetcher: tests never hit real PTT
# ---------------------------------------------------------------------------

def test_crawler_uses_injected_fetcher_for_article_fetch():
    captured: list[str] = []

    def fake_fetcher(url: str) -> str:
        captured.append(url)
        return FIXTURE_ARTICLE_HTML

    c = PttCrawler(fetcher=fake_fetcher, rate_limit_seconds=0)
    post, comments = c.fetch_article(ARTICLE_URL)
    assert captured == [ARTICLE_URL]
    assert post.title.startswith("[菜單]")
    assert len(comments) == 3


def test_crawler_uses_injected_fetcher_for_list_walk():
    captured: list[str] = []
    pages = {
        f"{PTT_BASE_URL}/bbs/PC_Shopping/index.html": FIXTURE_LIST_HTML,
        f"{PTT_BASE_URL}/bbs/PC_Shopping/index9000.html": "<html><body></body></html>",
    }

    def fake_fetcher(url: str) -> str:
        captured.append(url)
        return pages.get(url, "<html></html>")

    c = PttCrawler(fetcher=fake_fetcher, rate_limit_seconds=0)
    entries = c.list_recent_articles(pages=2)
    assert any("index.html" in u for u in captured)
    assert any("index9000.html" in u for u in captured)
    # 2 real entries from the first page, second page is empty.
    assert len(entries) == 2


def test_crawler_propagates_fetcher_errors_as_crawler_error():
    def failing_fetcher(url: str) -> str:
        raise CrawlerError("simulated network failure")

    c = PttCrawler(fetcher=failing_fetcher, rate_limit_seconds=0)
    with pytest.raises(CrawlerError) as exc:
        c.fetch_article(ARTICLE_URL)
    assert "network" in str(exc.value).lower() or "fetch" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Rate limit
# ---------------------------------------------------------------------------

def test_crawler_respects_rate_limit_between_fetches():
    import time

    timestamps: list[float] = []

    def fake_fetcher(url: str) -> str:
        timestamps.append(time.monotonic())
        return "<html></html>"

    c = PttCrawler(fetcher=fake_fetcher, rate_limit_seconds=0.05)
    c.fetch("https://example.com/a")
    c.fetch("https://example.com/b")
    assert timestamps[1] - timestamps[0] >= 0.05


# ---------------------------------------------------------------------------
# Import hygiene
# ---------------------------------------------------------------------------

def test_crawler_package_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.builder",
        "pc_agent.scoring",
        "pc_agent.compatibility",
        "pc_agent.llm",
        "pc_agent.agents",
        "pc_agent.orchestrator",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
    )
    pkg_dir = Path(crawler_pkg.__file__).parent
    offenders: list[str] = []
    for f in pkg_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
