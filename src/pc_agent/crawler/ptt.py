"""PTT PC_Shopping crawler.

Static parse methods (`parse_article_list_html`, `parse_article_html`) are
pure functions of HTML so the unit tests can call them with fixture strings
— no network access ever required for tests.

The default `_default_fetcher` uses stdlib `urllib.request` with an
`over18=1` cookie and a custom User-Agent. Tests inject `fetcher=` instead.

Out of scope: login, CAPTCHA, bypassing permission gates, page recursion
beyond a small N. The crawler is intentionally polite and minimal.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from pc_agent.crawler.base import BaseCrawler, CrawlerError
from pc_agent.models.enums import CommentType
from pc_agent.models.forum import ForumComment, ForumPost

PTT_BASE_URL = "https://www.ptt.cc"

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    )
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_article_id(url: str) -> str:
    """PTT URLs look like /bbs/<board>/M.<unix-ts>.A.<hex>.html. The
    M.<ts>.A.<hex> portion is a stable, unique identifier we use as the
    primary key. Fallback to a short SHA-256 of the URL if the pattern
    doesn't match."""
    m = re.search(r"M\.\d+\.A\.[0-9A-F]+", url)
    if m:
        return m.group(0)
    return "url-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]


def _extract_board_from_url(url: str) -> str:
    m = re.search(r"/bbs/([^/]+)/", url)
    return m.group(1) if m else "unknown"


def _parse_ptt_date(s: str) -> datetime | None:
    """PTT article timestamp is `Sat Apr 27 12:34:56 2024` (Asia/Taipei).
    We attach UTC tzinfo for MVP — relative recency calculations don't need
    perfect timezone fidelity."""
    parts = s.strip().split()
    if len(parts) != 5:
        return None
    _wday, mon_str, day_str, time_str, year_str = parts
    mon = _MONTHS.get(mon_str)
    if mon is None:
        return None
    try:
        day = int(day_str)
        year = int(year_str)
        h, m, sec = (int(x) for x in time_str.split(":"))
        return datetime(year, mon, day, h, m, sec, tzinfo=timezone.utc)
    except (ValueError, KeyError):
        return None


def _parse_ptt_comment_time(s: str, *, reference: datetime) -> datetime | None:
    """Comment time format: ` 1.2.3.4 04/27 13:00 ` (IP + MM/DD HH:MM).
    Year is inferred from `reference` (the parent post's posted_at).
    """
    m = re.search(r"(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{1,2})", s)
    if not m:
        return None
    mm, dd, hh, mi = (int(x) for x in m.groups())
    try:
        return datetime(reference.year, mm, dd, hh, mi, tzinfo=timezone.utc)
    except ValueError:
        return None


def _comment_id(post_id: str, idx: int, content: str) -> str:
    h = hashlib.sha256(f"{post_id}|{idx}|{content[:80]}".encode("utf-8")).hexdigest()
    return f"{post_id}:c{idx}:{h[:12]}"


def _parse_comment_type(s: str) -> CommentType:
    s = s.strip()
    if s == "推":
        return CommentType.PUSH
    if s == "噓":
        return CommentType.BOO
    return CommentType.ARROW


# ---------------------------------------------------------------------------
# Crawler
# ---------------------------------------------------------------------------

class PttCrawler(BaseCrawler):
    """Crawl a single PTT board (default: PC_Shopping)."""

    def __init__(
        self,
        *,
        board: str = "PC_Shopping",
        rate_limit_seconds: float = 1.0,
        fetcher=None,
    ) -> None:
        super().__init__(rate_limit_seconds=rate_limit_seconds, fetcher=fetcher)
        self.board = board

    # ---- request building ------------------------------------------------

    def _build_request(self, url: str):
        """Construct the urllib Request with over18 cookie + User-Agent.
        Exposed for tests so they can verify the cookie is set."""
        import urllib.request

        return urllib.request.Request(
            url,
            headers={
                "User-Agent": "pc-agent-mvp/0.1 (educational; not for commercial scraping)",
                "Cookie": "over18=1",
            },
        )

    def _default_fetcher(self, url: str) -> str:
        import urllib.error
        import urllib.request

        try:
            req = self._build_request(url)
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 — explicit https://www.ptt.cc URLs
                charset = resp.headers.get_content_charset() or "utf-8"
                return resp.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as exc:
            raise CrawlerError(f"HTTP {exc.code} for {url}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise CrawlerError(f"Network error for {url}: {exc}") from exc
        except TimeoutError as exc:
            raise CrawlerError(f"Timeout fetching {url}") from exc

    # ---- high-level fetch methods ---------------------------------------

    def list_recent_articles(self, *, pages: int = 1) -> list[dict[str, str | None]]:
        """Crawl up to `pages` index pages (walking the '上頁' link backward
        in time) and return a flat list of `{url, title, author}` dicts."""
        if pages < 1:
            return []
        cur_url = f"{PTT_BASE_URL}/bbs/{self.board}/index.html"
        results: list[dict[str, str | None]] = []
        seen: set[str] = set()
        for _ in range(pages):
            html = self.fetch(cur_url)
            entries = self.parse_article_list_html(html)
            for entry in entries:
                if entry["url"] not in seen:
                    seen.add(entry["url"])  # type: ignore[arg-type]
                    results.append(entry)
            prev = self._find_prev_page(html)
            if prev is None:
                break
            cur_url = prev
        return results

    def fetch_article(self, url: str) -> tuple[ForumPost, list[ForumComment]]:
        html = self.fetch(url)
        return self.parse_article_html(html, url=url)

    # ---- static HTML parsers (pure functions, no network) ---------------

    @staticmethod
    def parse_article_list_html(
        html: str, *, base_url: str = PTT_BASE_URL
    ) -> list[dict[str, str | None]]:
        """Return list of `{url, title, author, date_text}` per visible entry.

        `date_text` is the raw 'MM/DD' string PTT shows on the index page.
        We keep it as text — full posted_at lives on the article page and
        is parsed there. None when the meta block has no date div.
        """
        soup = BeautifulSoup(html, "html.parser")
        entries: list[dict[str, str | None]] = []
        for r_ent in soup.select("div.r-ent"):
            title_div = r_ent.select_one("div.title")
            if title_div is None:
                continue
            a = title_div.find("a")
            if a is None:
                # Deleted post (title is text-only) — skip.
                continue
            href = a.get("href", "") or ""
            url = (base_url + href) if href.startswith("/") else href
            title = a.get_text(strip=True)
            meta_div = r_ent.select_one("div.meta")
            author = None
            date_text = None
            if meta_div is not None:
                author_div = meta_div.select_one("div.author")
                if author_div is not None:
                    author = author_div.get_text(strip=True)
                date_div = meta_div.select_one("div.date")
                if date_div is not None:
                    date_text = date_div.get_text(strip=True)
            entries.append(
                {"url": url, "title": title, "author": author, "date_text": date_text}
            )
        return entries

    @staticmethod
    def _find_prev_page(html: str) -> str | None:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.select("div.btn-group-paging a.btn"):
            if "上頁" in a.get_text():
                href = a.get("href") or ""
                if href:
                    return PTT_BASE_URL + href if href.startswith("/") else href
        return None

    @staticmethod
    def parse_article_html(
        html: str, *, url: str
    ) -> tuple[ForumPost, list[ForumComment]]:
        soup = BeautifulSoup(html, "html.parser")
        main = soup.find(id="main-content")
        if main is None:
            raise CrawlerError(f"#main-content not found in article {url}")

        # Pull metalines out *before* extracting body text.
        meta: dict[str, str] = {}
        for ml in main.select("div.article-metaline"):
            tag = ml.select_one("span.article-meta-tag")
            val = ml.select_one("span.article-meta-value")
            if tag and val:
                meta[tag.get_text(strip=True)] = val.get_text(strip=True)
            ml.decompose()
        for ml2 in main.select("div.article-metaline-right"):
            ml2.decompose()

        # Pull push comments out *before* extracting body text.
        push_divs = list(main.select("div.push"))
        raw_comments: list[dict[str, str]] = []
        for idx, push in enumerate(push_divs):
            tag = push.select_one("span.push-tag")
            uid = push.select_one("span.push-userid")
            content = push.select_one("span.push-content")
            time_ip = push.select_one("span.push-ipdatetime")
            raw_comments.append(
                {
                    "comment_type_raw": tag.get_text(strip=True) if tag else "→",
                    "author": uid.get_text(strip=True) if uid else "unknown",
                    "text": (content.get_text() if content else "").lstrip(":：").strip(),
                    "time_ip": time_ip.get_text(strip=True) if time_ip else "",
                    "idx": str(idx),
                }
            )
            push.decompose()

        # Drop the "※ 發信站: ..." footer noise.
        for span in main.select("span.f2"):
            span.decompose()

        body_text = main.get_text("\n").strip()

        posted_at = _parse_ptt_date(meta.get("時間", ""))
        if posted_at is None:
            raise CrawlerError(f"Could not parse posted_at from article {url}")

        article_id = _extract_article_id(url)
        author_raw = meta.get("作者", "unknown")
        # "user01 (User One)" → keep just the userid before the space.
        author = author_raw.split()[0] if author_raw else "unknown"
        title = meta.get("標題", "")

        post = ForumPost(
            id=article_id,
            source="ptt",
            board=_extract_board_from_url(url),
            author=author,
            title=title,
            posted_at=posted_at,
            body_text=body_text,
            url=url,
        )

        comments: list[ForumComment] = []
        for rc in raw_comments:
            idx = int(rc["idx"])
            commented_at = _parse_ptt_comment_time(rc["time_ip"], reference=posted_at)
            comments.append(
                ForumComment(
                    id=_comment_id(article_id, idx, rc["text"]),
                    post_id=article_id,
                    author=rc["author"] or "unknown",
                    commented_at=commented_at or posted_at,
                    text=rc["text"],
                    comment_type=_parse_comment_type(rc["comment_type_raw"]),
                )
            )

        return post, comments
