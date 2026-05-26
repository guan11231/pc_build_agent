#!/usr/bin/env python3
"""Direct CLI for the price update pipeline.

For most usage prefer the unified runner:

    uv run python scripts/run_background_job.py price-update --db data/pc_agent.db

This script exists for ad-hoc / manual runs and prints the
`PriceUpdateReport` directly without the BackgroundTask wrapper.

Examples:

    uv run python scripts/update_prices.py --db data/pc_agent.db
    uv run python scripts/update_prices.py --db data/pc_agent.db --dry-run
    uv run python scripts/update_prices.py --db data/pc_agent.db \\
        --component-id cpu_amd_ryzen_5_7500f --component-id gpu_nvidia_rtx_4070

Exit codes:
    0 = pipeline ran successfully and report.errors is empty
    1 = pipeline ran but report.errors is non-empty
    2 = invalid invocation (argparse failure)

`--dry-run` only skips writes to component_prices; it still fetches +
matches against the live provider. The only fully-offline runner in
this project is `scripts/run_mvp_demo.py`.
"""

from __future__ import annotations

import argparse
import sys

from pc_agent.db import Repository
from pc_agent.pricing import CoolPCPriceProvider, update_component_prices


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Refresh component_prices using a PriceProvider (default: CoolPC).",
    )
    parser.add_argument("--db", required=True, help="Path to SQLite database.")
    parser.add_argument(
        "--component-id",
        action="append",
        dest="component_ids",
        default=None,
        help="Restrict to specific component_id(s); may be repeated.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch + match but do not write to component_prices.",
    )

    args = parser.parse_args(argv)

    provider = CoolPCPriceProvider()
    repo = Repository(args.db)
    try:
        report = update_component_prices(
            repo,
            provider,
            component_ids=args.component_ids,
            dry_run=args.dry_run,
        )
    finally:
        repo.close()

    print(report.model_dump_json(indent=2))
    return 0 if not report.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
