"""SQLite-backed repository.

Pure stdlib sqlite3 — no external ORM. Designed to be easy to swap for
PostgreSQL later by replacing this file alone.

Effective-price priority (per spec):
  1. Latest non-stale coolpc price.
  2. Latest non-stale price from any other source (forum, manual, ...).
  3. components.seed_price_twd fallback, labelled source="seed_fallback".

Staleness:
  * coolpc → 24 h
  * forum  → 30 d
  * other  → always fresh (no expiry in MVP)
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from pc_agent.models.component import Component
from pc_agent.models.enums import CommentType, ComponentType, ExtractedBy, ParseStatus
from pc_agent.models.forum import ExtractedBuild, ExtractedItem, ForumComment, ForumPost
from pc_agent.models.scoring import ForumScore
from pc_agent.pricing.price_record import EffectivePrice, PriceRecord

SCHEMA_PATH: Path = Path(__file__).parent / "schema.sql"

# Per-source freshness thresholds.
_FRESH_LIMITS: dict[str, timedelta] = {
    "coolpc": timedelta(hours=24),
    "forum": timedelta(days=30),
}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _opt_iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _opt_parse(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class Repository:
    """Thin CRUD layer over the three tables defined in schema.sql."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    # -- lifecycle -------------------------------------------------------

    def initialize(self, schema_path: str | Path = SCHEMA_PATH) -> None:
        with open(schema_path, "r", encoding="utf-8") as f:
            self._conn.executescript(f.read())
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Repository":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- components ------------------------------------------------------

    def upsert_component(self, component: Component) -> None:
        now = _utcnow_iso()
        spec_json = component.spec.model_dump_json()
        aliases_json = json.dumps(component.aliases, ensure_ascii=False)
        self._conn.execute(
            """
            INSERT INTO components (
                id, type, brand, model, aliases_json, spec_json,
                seed_price_twd, price_updated_at, last_seen_post_id,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                type = excluded.type,
                brand = excluded.brand,
                model = excluded.model,
                aliases_json = excluded.aliases_json,
                spec_json = excluded.spec_json,
                seed_price_twd = excluded.seed_price_twd,
                price_updated_at = excluded.price_updated_at,
                last_seen_post_id = excluded.last_seen_post_id,
                updated_at = excluded.updated_at
            """,
            (
                component.id,
                component.type.value,
                component.brand,
                component.model,
                aliases_json,
                spec_json,
                component.seed_price_twd,
                _opt_iso(component.price_updated_at),
                component.last_seen_post_id,
                now,
                now,
            ),
        )
        self._conn.commit()

    def get_component_by_id(self, component_id: str) -> Component | None:
        row = self._conn.execute(
            "SELECT * FROM components WHERE id = ?", (component_id,)
        ).fetchone()
        return self._row_to_component(row) if row else None

    def list_components(self) -> list[Component]:
        rows = self._conn.execute("SELECT * FROM components ORDER BY type, id").fetchall()
        return [self._row_to_component(r) for r in rows]

    def list_components_by_type(self, ctype: ComponentType) -> list[Component]:
        rows = self._conn.execute(
            "SELECT * FROM components WHERE type = ? ORDER BY id", (ctype.value,)
        ).fetchall()
        return [self._row_to_component(r) for r in rows]

    def search_components_by_alias(self, alias: str) -> list[Component]:
        """Linear scan; sufficient for MVP (≤ 100 parts)."""
        needle = alias.lower()
        results: list[Component] = []
        for c in self.list_components():
            haystack = [c.model.lower(), c.id.lower(), *(a.lower() for a in c.aliases)]
            if any(needle == h for h in haystack):
                results.append(c)
        return results

    def _row_to_component(self, row: sqlite3.Row) -> Component:
        return Component.model_validate(
            {
                "id": row["id"],
                "type": row["type"],
                "brand": row["brand"],
                "model": row["model"],
                "aliases": json.loads(row["aliases_json"]),
                "spec": json.loads(row["spec_json"]),
                "seed_price_twd": row["seed_price_twd"],
                "price_updated_at": _opt_parse(row["price_updated_at"]),
                "last_seen_post_id": row["last_seen_post_id"],
            }
        )

    # -- forum scores ----------------------------------------------------

    def upsert_forum_score(self, fs: ForumScore) -> None:
        self._conn.execute(
            """
            INSERT INTO forum_scores (
                component_id, positive_score, negative_score,
                controversy_score, evidence_count, recency_score,
                final_forum_score, computed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(component_id) DO UPDATE SET
                positive_score = excluded.positive_score,
                negative_score = excluded.negative_score,
                controversy_score = excluded.controversy_score,
                evidence_count = excluded.evidence_count,
                recency_score = excluded.recency_score,
                final_forum_score = excluded.final_forum_score,
                computed_at = excluded.computed_at
            """,
            (
                fs.component_id,
                fs.positive_score,
                fs.negative_score,
                fs.controversy_score,
                fs.evidence_count,
                fs.recency_score,
                fs.final_forum_score,
                fs.computed_at.isoformat(),
            ),
        )
        self._conn.commit()

    def get_forum_score_by_component_id(self, component_id: str) -> ForumScore | None:
        row = self._conn.execute(
            "SELECT * FROM forum_scores WHERE component_id = ?", (component_id,)
        ).fetchone()
        return self._row_to_forum_score(row) if row else None

    def list_forum_scores(self) -> list[ForumScore]:
        rows = self._conn.execute(
            "SELECT * FROM forum_scores ORDER BY component_id"
        ).fetchall()
        return [self._row_to_forum_score(r) for r in rows]

    def _row_to_forum_score(self, row: sqlite3.Row) -> ForumScore:
        return ForumScore(
            component_id=row["component_id"],
            positive_score=row["positive_score"],
            negative_score=row["negative_score"],
            controversy_score=row["controversy_score"],
            evidence_count=row["evidence_count"],
            recency_score=row["recency_score"],
            final_forum_score=row["final_forum_score"],
            computed_at=datetime.fromisoformat(row["computed_at"]),
        )

    # -- prices ----------------------------------------------------------

    def upsert_component_price(self, pr: PriceRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO component_prices (
                id, component_id, source, source_product_name,
                price_twd, available_status, source_url,
                fetched_at, raw_payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(component_id, source, source_product_name) DO UPDATE SET
                price_twd = excluded.price_twd,
                available_status = excluded.available_status,
                source_url = excluded.source_url,
                fetched_at = excluded.fetched_at,
                raw_payload_json = excluded.raw_payload_json
            """,
            (
                pr.id,
                pr.component_id,
                pr.source,
                pr.source_product_name,
                pr.price_twd,
                pr.available_status,
                pr.source_url,
                pr.fetched_at.isoformat(),
                pr.raw_payload_json,
            ),
        )
        self._conn.commit()

    def get_latest_price_for_component(self, component_id: str) -> PriceRecord | None:
        row = self._conn.execute(
            """
            SELECT * FROM component_prices
            WHERE component_id = ?
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (component_id,),
        ).fetchone()
        return self._row_to_price(row) if row else None

    def list_prices_for_component(self, component_id: str) -> list[PriceRecord]:
        rows = self._conn.execute(
            """
            SELECT * FROM component_prices
            WHERE component_id = ?
            ORDER BY fetched_at DESC
            """,
            (component_id,),
        ).fetchall()
        return [self._row_to_price(r) for r in rows]

    def list_latest_prices_by_source(self, source: str) -> list[PriceRecord]:
        """Per-component latest price observed from `source`."""
        rows = self._conn.execute(
            """
            SELECT cp.*
            FROM component_prices cp
            JOIN (
                SELECT component_id, MAX(fetched_at) AS max_at
                FROM component_prices
                WHERE source = ?
                GROUP BY component_id
            ) latest
              ON cp.component_id = latest.component_id
             AND cp.fetched_at = latest.max_at
            WHERE cp.source = ?
            ORDER BY cp.component_id
            """,
            (source, source),
        ).fetchall()
        return [self._row_to_price(r) for r in rows]

    def get_effective_price_for_component(
        self, component_id: str, *, now: datetime | None = None
    ) -> EffectivePrice | None:
        now = now or datetime.now(timezone.utc)
        all_prices = self.list_prices_for_component(component_id)
        fresh = [p for p in all_prices if _is_fresh(p, now)]

        coolpc_fresh = [p for p in fresh if p.source == "coolpc" and p.price_twd is not None]
        if coolpc_fresh:
            best = max(coolpc_fresh, key=lambda p: p.fetched_at)
            return EffectivePrice(
                component_id=component_id,
                price_twd=best.price_twd,  # type: ignore[arg-type]
                source=best.source,
                fetched_at=best.fetched_at,
                is_fresh=True,
            )

        other_fresh = [p for p in fresh if p.source != "coolpc" and p.price_twd is not None]
        if other_fresh:
            best = max(other_fresh, key=lambda p: p.fetched_at)
            return EffectivePrice(
                component_id=component_id,
                price_twd=best.price_twd,  # type: ignore[arg-type]
                source=best.source,
                fetched_at=best.fetched_at,
                is_fresh=True,
            )

        comp = self.get_component_by_id(component_id)
        if comp is not None and comp.seed_price_twd is not None:
            return EffectivePrice(
                component_id=component_id,
                price_twd=comp.seed_price_twd,
                source="seed_fallback",
                fetched_at=None,
                is_fresh=False,
            )
        return None

    def _row_to_price(self, row: sqlite3.Row) -> PriceRecord:
        return PriceRecord(
            id=row["id"],
            component_id=row["component_id"],
            source=row["source"],
            source_product_name=row["source_product_name"] or "",
            price_twd=row["price_twd"],
            available_status=row["available_status"] or "unknown",
            source_url=row["source_url"],
            fetched_at=datetime.fromisoformat(row["fetched_at"]),
            raw_payload_json=row["raw_payload_json"],
        )

    # -- forum_posts -----------------------------------------------------

    def upsert_forum_post(self, post: ForumPost) -> None:
        self._conn.execute(
            """
            INSERT INTO forum_posts (
                id, source, board, author, title,
                posted_at, body_text, url, crawled_at, parse_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                source = excluded.source,
                board = excluded.board,
                author = excluded.author,
                title = excluded.title,
                posted_at = excluded.posted_at,
                body_text = excluded.body_text,
                url = excluded.url,
                crawled_at = excluded.crawled_at,
                parse_status = excluded.parse_status
            """,
            (
                post.id, post.source, post.board, post.author, post.title,
                _opt_iso(post.posted_at), post.body_text, post.url,
                post.crawled_at.isoformat(), post.parse_status.value,
            ),
        )
        self._conn.commit()

    def get_forum_post_by_id(self, post_id: str) -> ForumPost | None:
        row = self._conn.execute(
            "SELECT * FROM forum_posts WHERE id = ?", (post_id,)
        ).fetchone()
        return self._row_to_post(row) if row else None

    def list_forum_posts(
        self, *, source: str | None = None, status: ParseStatus | None = None
    ) -> list[ForumPost]:
        clauses: list[str] = []
        params: list[str] = []
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if status is not None:
            clauses.append("parse_status = ?")
            params.append(status.value)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM forum_posts {where} ORDER BY crawled_at DESC",
            params,
        ).fetchall()
        return [self._row_to_post(r) for r in rows]

    def _row_to_post(self, row: sqlite3.Row) -> ForumPost:
        return ForumPost(
            id=row["id"],
            source=row["source"],
            board=row["board"],
            author=row["author"] or "",
            title=row["title"],
            posted_at=_opt_parse(row["posted_at"]) or datetime.fromisoformat(row["crawled_at"]),
            body_text=row["body_text"],
            url=row["url"],
            crawled_at=datetime.fromisoformat(row["crawled_at"]),
            parse_status=ParseStatus(row["parse_status"]),
        )

    # -- forum_comments --------------------------------------------------

    def upsert_forum_comment(self, comment: ForumComment) -> None:
        self._conn.execute(
            """
            INSERT INTO forum_comments (
                id, post_id, author, commented_at, text, comment_type
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                author = excluded.author,
                commented_at = excluded.commented_at,
                text = excluded.text,
                comment_type = excluded.comment_type
            """,
            (
                comment.id,
                comment.post_id,
                comment.author,
                comment.commented_at.isoformat() if comment.commented_at else None,
                comment.text,
                comment.comment_type.value if comment.comment_type else None,
            ),
        )
        self._conn.commit()

    def list_comments_by_post_id(self, post_id: str) -> list[ForumComment]:
        rows = self._conn.execute(
            "SELECT * FROM forum_comments WHERE post_id = ? ORDER BY commented_at",
            (post_id,),
        ).fetchall()
        return [self._row_to_comment(r) for r in rows]

    def _row_to_comment(self, row: sqlite3.Row) -> ForumComment:
        commented_at = _opt_parse(row["commented_at"])
        # ForumComment.commented_at is required; if NULL came from DB (legacy
        # rows or malformed crawl), substitute epoch as a defensive default
        # rather than crashing — caller can still inspect & filter.
        if commented_at is None:
            commented_at = datetime(1970, 1, 1, tzinfo=timezone.utc)
        return ForumComment(
            id=row["id"],
            post_id=row["post_id"],
            author=row["author"] or "unknown",
            commented_at=commented_at,
            text=row["text"],
            comment_type=CommentType(row["comment_type"]) if row["comment_type"] else CommentType.ARROW,
        )

    # -- extracted_builds ------------------------------------------------

    def upsert_extracted_build(self, build: ExtractedBuild) -> None:
        items_json = json.dumps(
            {
                ctype.value: item.model_dump(mode="json")
                for ctype, item in build.items.items()
            },
            ensure_ascii=False,
        )
        self._conn.execute(
            """
            INSERT INTO extracted_builds (
                id, post_id, budget_twd, usage_label,
                items_json, extracted_by, schema_valid
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                post_id = excluded.post_id,
                budget_twd = excluded.budget_twd,
                usage_label = excluded.usage_label,
                items_json = excluded.items_json,
                extracted_by = excluded.extracted_by,
                schema_valid = excluded.schema_valid
            """,
            (
                build.id,
                build.post_id,
                build.budget_twd,
                build.usage_label,
                items_json,
                build.extracted_by.value,
                1 if build.schema_valid else 0,
            ),
        )
        self._conn.commit()

    def list_extracted_builds_by_post_id(self, post_id: str) -> list[ExtractedBuild]:
        rows = self._conn.execute(
            "SELECT * FROM extracted_builds WHERE post_id = ? ORDER BY id",
            (post_id,),
        ).fetchall()
        return [self._row_to_extracted_build(r) for r in rows]

    def _row_to_extracted_build(self, row: sqlite3.Row) -> ExtractedBuild:
        items_raw = json.loads(row["items_json"])
        items: dict[ComponentType, ExtractedItem] = {
            ComponentType(k): ExtractedItem.model_validate(v)
            for k, v in items_raw.items()
        }
        return ExtractedBuild(
            id=row["id"],
            post_id=row["post_id"],
            budget_twd=row["budget_twd"],
            usage_label=row["usage_label"],
            items=items,
            extracted_by=ExtractedBy(row["extracted_by"]),
            schema_valid=bool(row["schema_valid"]),
        )

    # -- bulk helpers (mainly for seed_db / tests) -----------------------

    def upsert_components(self, components: Iterable[Component]) -> int:
        n = 0
        for c in components:
            self.upsert_component(c)
            n += 1
        return n


def _is_fresh(price: PriceRecord, now: datetime) -> bool:
    if price.price_twd is None:
        return False
    limit = _FRESH_LIMITS.get(price.source)
    if limit is None:
        # Sources without an explicit limit (manual, seed, ...) are always fresh.
        return True
    age = now - price.fetched_at
    return age <= limit
