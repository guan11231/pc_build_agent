#!/usr/bin/env python3
"""CLI wrapper: recompute every component's ForumScore from cached forum data.

Usage:
    uv run python scripts/recompute_forum_scores.py [--db PATH] [--alias-dict PATH]

This script is glue: it lives outside the reviewer module so the reviewer
itself doesn't import the parser package. The alias dict is loaded via the
parser helper here and passed in as a parameter.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from pc_agent.agents.reviewer import recompute_forum_scores
from pc_agent.db import Repository
from pc_agent.parser import DEFAULT_ALIAS_PATH, load_alias_dict


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Recompute forum_scores from cached forum_posts + comments + extracted_builds."
    )
    parser.add_argument(
        "--db",
        default="data/pc_agent.db",
        help="Path to the SQLite database (default: data/pc_agent.db).",
    )
    parser.add_argument(
        "--alias-dict",
        default=str(DEFAULT_ALIAS_PATH),
        help=f"Path to alias_dict.yaml (default: {DEFAULT_ALIAS_PATH}).",
    )
    args = parser.parse_args()

    alias_dict = load_alias_dict(Path(args.alias_dict))
    repo = Repository(args.db)
    try:
        n = recompute_forum_scores(repo, alias_dict=alias_dict)
    finally:
        repo.close()
    print(f"Recomputed and upserted ForumScore for {n} component(s).")


if __name__ == "__main__":
    main()
