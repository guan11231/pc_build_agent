"""Seed-loading helper.

Reads `data/seed_components.yaml`, validates each entry through the
`Component` schema, and upserts into the SQLite DB. Idempotent thanks to
ON CONFLICT(id) DO UPDATE in `upsert_component`.

The CLI wrapper lives at scripts/seed_db.py; tests import `seed_db` here
directly.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from pc_agent.db.repository import SCHEMA_PATH, Repository
from pc_agent.models.component import Component

# Repository directory is …/src/pc_agent/db ; project root is two up.
DEFAULT_SEED_PATH: Path = (
    Path(__file__).resolve().parent.parent.parent.parent / "data" / "seed_components.yaml"
)


def load_components_from_yaml(seed_path: str | Path = DEFAULT_SEED_PATH) -> list[Component]:
    with open(seed_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict) or "components" not in raw:
        raise ValueError(
            f"{seed_path} must be a mapping with a top-level 'components' key."
        )
    return [Component.model_validate(entry) for entry in raw["components"]]


def seed_db(
    db_path: str | Path,
    *,
    seed_path: str | Path = DEFAULT_SEED_PATH,
    schema_path: str | Path = SCHEMA_PATH,
) -> int:
    """Initialise schema (if missing) and upsert every seed component.

    Returns the number of components written. Safe to call repeatedly —
    each call upserts the same ids, so the table size stays stable.
    """
    components = load_components_from_yaml(seed_path)
    repo = Repository(db_path)
    try:
        repo.initialize(schema_path)
        return repo.upsert_components(components)
    finally:
        repo.close()
