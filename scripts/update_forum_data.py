#!/usr/bin/env python3
"""CLI wrapper: run the PTT → SQLite forum data pipeline.

Usage:
    uv run python scripts/update_forum_data.py --db data/pc_agent.db --pages 2
    uv run python scripts/update_forum_data.py --db data/pc_agent.db --pages 1 --dry-run

Tests should call `pc_agent.forum_pipeline.update.update_forum_data` directly
with a fake crawler — this CLI exists for human use.

Exit codes:
    0 = pipeline ran successfully and report.errors is empty
    1 = pipeline ran but report.errors is non-empty (e.g. network outage)
    2 = invalid invocation (pages out of [MIN_PAGES, MAX_PAGES])

`--dry-run` only skips DB writes + ForumScore recompute; it still
fetches and parses PTT pages. The only fully-offline runner in this
project is `scripts/run_mvp_demo.py`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pc_agent.db import Repository
from pc_agent.forum_pipeline import MAX_PAGES, MIN_PAGES, update_forum_data
from pc_agent.parser import DEFAULT_ALIAS_PATH, load_alias_dict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Crawl PTT PC_Shopping, parse menus, recompute ForumScore."
    )
    parser.add_argument(
        "--db", required=True, help="Path to the SQLite database."
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=1,
        help=f"PTT index pages to walk ({MIN_PAGES}..{MAX_PAGES}). Default: 1.",
    )
    parser.add_argument(
        "--alias-dict",
        default=str(DEFAULT_ALIAS_PATH),
        help=f"Path to alias_dict.yaml. Default: {DEFAULT_ALIAS_PATH}",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Dry-run still fetches and parses forum pages, but does NOT write to "
            "the database and does NOT recompute ForumScore. Useful for inspecting "
            "what a real run would produce."
        ),
    )
    args = parser.parse_args(argv)

    alias_dict = load_alias_dict(Path(args.alias_dict))
    repo = Repository(args.db)
    try:
        report = update_forum_data(
            repo,
            pages=args.pages,
            alias_dict=alias_dict,
            dry_run=args.dry_run,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        repo.close()
        return 2
    finally:
        repo.close()

    print(report.model_dump_json(indent=2))
    # Non-zero exit if anything went wrong, so cron / CI can detect it.
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
