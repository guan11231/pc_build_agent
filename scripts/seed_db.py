#!/usr/bin/env python3
"""CLI wrapper: load seed components into a SQLite DB.

Usage:
    uv run python scripts/seed_db.py [--db PATH] [--seed PATH]

The actual logic lives in `pc_agent.db.seed.seed_db` so tests can import it
directly without spawning a subprocess.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from pc_agent.db.seed import DEFAULT_SEED_PATH, seed_db

DEFAULT_DB_PATH = Path("data") / "pc_agent.db"


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the pc-agent SQLite DB.")
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help=f"SQLite path (default: {DEFAULT_DB_PATH}).",
    )
    parser.add_argument(
        "--seed",
        default=str(DEFAULT_SEED_PATH),
        help=f"Seed YAML path (default: {DEFAULT_SEED_PATH}).",
    )
    args = parser.parse_args()

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    n = seed_db(db_path, seed_path=args.seed)
    print(f"Upserted {n} components into {db_path}")


if __name__ == "__main__":
    main()
