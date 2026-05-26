#!/usr/bin/env python3
"""Manual / cron-friendly runner for BackgroundTasks.

Designed to be invoked by an external scheduler (cron / systemd / GitHub
Actions) or by NousResearch Hermes. This script never runs as part of the
recommendation hot path.

Examples:

    uv run python scripts/run_background_job.py forum-update \\
        --db data/pc_agent.db --pages 1 \\
        --alias-dict data/alias_dict.yaml

    uv run python scripts/run_background_job.py forum-update \\
        --db data/pc_agent.db --pages 1 --dry-run

    uv run python scripts/run_background_job.py price-update \\
        --db data/pc_agent.db --dry-run

Exit codes:
    0 = task ran successfully (TaskReport.success is True)
    1 = task reported errors (TaskReport.success is False)
    2 = invalid invocation (argparse failure, e.g. missing subcommand)

`--dry-run` controls DB writes, not network access. Only
`scripts/run_mvp_demo.py` is guaranteed offline.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pc_agent.background import CronRunner, ForumUpdateTask, PriceUpdateTask
from pc_agent.forum_pipeline import MAX_PAGES, MIN_PAGES
from pc_agent.parser import DEFAULT_ALIAS_PATH


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a single pc-agent background task. Scheduling is the "
            "caller's responsibility (cron, Hermes, ...)."
        ),
    )
    subparsers = parser.add_subparsers(dest="task_name", required=True)

    forum = subparsers.add_parser(
        "forum-update",
        help="Crawl PTT, parse menus, recompute ForumScore.",
    )
    forum.add_argument("--db", required=True, help="Path to SQLite database.")
    forum.add_argument(
        "--pages",
        type=int,
        default=1,
        help=f"PTT index pages to walk ({MIN_PAGES}..{MAX_PAGES}). Default: 1.",
    )
    forum.add_argument(
        "--alias-dict",
        default=str(DEFAULT_ALIAS_PATH),
        help=f"Path to alias_dict.yaml. Default: {DEFAULT_ALIAS_PATH}",
    )
    forum.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Dry-run fetches + parses but does NOT write to the DB and "
            "skips ForumScore recompute."
        ),
    )

    price = subparsers.add_parser(
        "price-update",
        help="Refresh component_prices from a configured PriceProvider (default: CoolPC).",
    )
    price.add_argument("--db", required=True, help="Path to SQLite database.")
    price.add_argument(
        "--component-id",
        action="append",
        dest="component_ids",
        default=None,
        help="Restrict to a specific component_id (may be passed multiple times).",
    )
    price.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Dry-run fetches + matches but does NOT write to component_prices."
        ),
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    runner = CronRunner()

    if args.task_name == "forum-update":
        runner.register(
            ForumUpdateTask(
                db_path=args.db,
                pages=args.pages,
                alias_dict_path=args.alias_dict,
                dry_run=args.dry_run,
            )
        )
    elif args.task_name == "price-update":
        runner.register(
            PriceUpdateTask(
                db_path=args.db,
                component_ids=args.component_ids,
                dry_run=args.dry_run,
            )
        )
    else:  # pragma: no cover — argparse's `required=True` already filters this
        print(f"error: unknown task {args.task_name!r}", file=sys.stderr)
        return 2

    report = runner.run(args.task_name)
    print(report.model_dump_json(indent=2))
    return 0 if report.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
