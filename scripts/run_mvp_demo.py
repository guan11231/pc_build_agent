#!/usr/bin/env python3
"""End-to-end MVP demo.

Runs the entire pc-agent pipeline against bundled fixtures — never
touches PTT, CoolPC, or any external service. Produces:

  * a fresh demo SQLite DB (default: data/demo_pc_agent.db),
  * an updated `component_prices` table (CoolPC fixture → 9 listings),
  * a parsed PTT article in `forum_posts` + `forum_comments` +
    `extracted_builds`,
  * recomputed `forum_scores`,
  * two recommendations (gaming 50k, office iGPU 30k) rendered to
    stdout AND a JSON dump to `--output`.

The script is safe to invoke without LOCAL_LLM_* env vars; it uses the
rule-based explainer.

    uv run python scripts/run_mvp_demo.py
    uv run python scripts/run_mvp_demo.py --db /tmp/x.db --output /tmp/x.json --reset

Exit codes:
    0 = ran end-to-end (price update may have warnings)
    1 = orchestrator / pipeline reported errors
    2 = bad CLI invocation
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from pc_agent.agents.explainer import render_text
from pc_agent.agents.reviewer import recompute_forum_scores
from pc_agent.crawler import PttCrawler
from pc_agent.db import Repository, seed_db
from pc_agent.models.enums import Usage
from pc_agent.models.requirement import UserRequirement
from pc_agent.orchestrator import recommend
from pc_agent.parser import DEFAULT_ALIAS_PATH, load_alias_dict, parse_post
from pc_agent.pricing import CoolPCPriceProvider, update_component_prices

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_DB = REPO_ROOT / "data" / "demo_pc_agent.db"
DEFAULT_OUTPUT = REPO_ROOT / "outputs" / "demo_report.json"
DEFAULT_COOLPC_FIXTURE = REPO_ROOT / "examples" / "fixtures" / "coolpc_listing_sample.txt"
DEFAULT_PTT_FIXTURE = REPO_ROOT / "examples" / "fixtures" / "ptt_article_sample.html"


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    db_path = Path(args.db)
    if args.reset and db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    _step("1/6 seed", f"seeding components → {db_path}")
    seed_db(db_path)

    coolpc_text = Path(args.coolpc_fixture).read_text(encoding="utf-8")
    ptt_html = Path(args.ptt_fixture).read_text(encoding="utf-8")
    alias_dict = load_alias_dict(Path(args.alias_dict))

    repo = Repository(db_path)
    try:
        _step("2/6 price-update", "applying CoolPC fixture (offline)")
        price_provider = CoolPCPriceProvider(
            fetcher=lambda _url: coolpc_text,
            rate_limit_seconds=0,
        )
        price_report = update_component_prices(repo, price_provider)
        _summarise_price_update(price_report)

        _step("3/6 forum ingest", "parsing PTT article fixture (offline)")
        post, comments = PttCrawler.parse_article_html(
            ptt_html,
            url="https://www.ptt.cc/bbs/PC_Shopping/M.1716548400.A.DEM.html",
        )
        repo.upsert_forum_post(post)
        for comment in comments:
            repo.upsert_forum_comment(comment)
        print(f"   stored 1 post, {len(comments)} comments")

        _step("4/6 parser", "extracting build from forum post")
        components_map = {c.id: c for c in repo.list_components()}
        extracted = parse_post(post, alias_dict=alias_dict, components=components_map)
        if extracted.items:
            repo.upsert_extracted_build(extracted)
            print(f"   parsed {len(extracted.items)} menu items")
        else:
            print("   no menu items extracted (post is not a 菜單 format)")

        _step("5/6 reviewer", "recomputing forum_scores")
        n_scores = recompute_forum_scores(repo, alias_dict=alias_dict)
        print(f"   updated {n_scores} forum_scores row(s)")

        _step("6/6 recommend", "running gaming + office recommendations")
        gaming_req = UserRequirement(
            budget_twd=50_000,
            usage=Usage.GAMING,
            raw_input="MVP demo — gaming 50k, 1440p",
        )
        gaming_report = recommend(gaming_req, repo)

        office_req = UserRequirement(
            budget_twd=30_000,
            usage=Usage.OFFICE,
            raw_input="MVP demo — office iGPU 30k",
        )
        office_report = recommend(office_req, repo)
    finally:
        repo.close()

    # ---- terminal summary --------------------------------------------
    print()
    print("=" * 64)
    print("MVP Demo — Gaming 50k")
    print("=" * 64)
    print(render_text(gaming_report))
    print()
    print("=" * 64)
    print("MVP Demo — Office iGPU 30k")
    print("=" * 64)
    print(render_text(office_report))

    # ---- structured JSON ---------------------------------------------
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "external_io": False,
        "fixtures": {
            "coolpc": str(args.coolpc_fixture),
            "ptt_article": str(args.ptt_fixture),
        },
        "price_update": price_report.model_dump(mode="json"),
        "forum_scores_updated": n_scores,
        "gaming_recommendation": gaming_report.model_dump(mode="json"),
        "office_recommendation": office_report.model_dump(mode="json"),
    }
    output_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    print(f"\nJSON report → {output_path}")

    # Demo success = no errors. Price warnings are informational.
    has_errors = bool(price_report.errors)
    return 1 if has_errors else 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "End-to-end MVP demo: seed → CoolPC fixture → PTT fixture → "
            "ForumScore → recommendations. Touches no external services."
        ),
    )
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument(
        "--reset", action="store_true",
        help="Delete the existing DB before seeding (use for a clean demo run).",
    )
    parser.add_argument("--coolpc-fixture", default=str(DEFAULT_COOLPC_FIXTURE))
    parser.add_argument("--ptt-fixture", default=str(DEFAULT_PTT_FIXTURE))
    parser.add_argument("--alias-dict", default=str(DEFAULT_ALIAS_PATH))
    return parser.parse_args(argv)


def _step(tag: str, message: str) -> None:
    print(f"[{tag}] {message}")


def _summarise_price_update(report) -> None:
    print(
        f"   provider={report.provider_name} "
        f"matched={report.matched_count} "
        f"upserted={report.upserted_count} "
        f"skipped={report.skipped_count} "
        f"warnings={report.warning_count}"
    )
    for w in report.warnings[:5]:
        print(f"   ⚠ {w}")
    if report.warning_count > 5:
        print(f"   … (+{report.warning_count - 5} more warnings)")


if __name__ == "__main__":
    raise SystemExit(main())
