"""Parser L2 — alias normalisation.

Maps raw item text (e.g. "AMD Ryzen 5 7500F (Wraith Stealth)") to a known
canonical Component id (e.g. "cpu_amd_ryzen_5_7500f") using
`data/alias_dict.yaml`. If no confident match is found we keep raw_text and
set component_id=None — we never invent ids.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from pc_agent.models.component import Component
from pc_agent.models.enums import ComponentType
from pc_agent.models.forum import ExtractedItem

DEFAULT_ALIAS_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent / "data" / "alias_dict.yaml"
)


def load_alias_dict(path: str | Path = DEFAULT_ALIAS_PATH) -> dict[str, str]:
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict) or "aliases" not in raw:
        raise ValueError(f"{path} must contain a top-level 'aliases' mapping")
    return {str(k): str(v) for k, v in raw["aliases"].items()}


def _match_alias(
    raw_text: str,
    alias_dict: dict[str, str],
    components: dict[str, Component] | None,
) -> str | None:
    if not raw_text:
        return None
    raw_lower = raw_text.lower().strip()

    # 1. Exact case-insensitive match against an alias key.
    for alias, comp_id in alias_dict.items():
        if alias.lower() == raw_lower:
            return comp_id

    # 2. Substring containment — longest alias wins.
    contains: list[tuple[int, str]] = []
    for alias, comp_id in alias_dict.items():
        if alias.lower() in raw_lower:
            contains.append((len(alias), comp_id))
    if contains:
        contains.sort(reverse=True)
        return contains[0][1]

    # 3. Fall back to Component.aliases / Component.model if a components map
    #    is supplied (e.g. when running against a live repository).
    if components:
        for comp in components.values():
            haystack = [comp.model, *comp.aliases]
            for needle in haystack:
                if needle.lower() in raw_lower:
                    return comp.id

    return None


def normalize_items(
    items: dict[ComponentType, ExtractedItem],
    *,
    alias_dict: dict[str, str],
    components: dict[str, Component] | None = None,
) -> dict[ComponentType, ExtractedItem]:
    """Return a new items dict with component_id filled in where possible.
    Items that already have a component_id are kept untouched."""
    out: dict[ComponentType, ExtractedItem] = {}
    for ctype, item in items.items():
        if item.component_id is not None:
            out[ctype] = item
            continue
        comp_id = _match_alias(item.raw_text, alias_dict, components)
        if comp_id is not None:
            out[ctype] = item.model_copy(
                update={
                    "component_id": comp_id,
                    "confidence": min(1.0, item.confidence + 0.1),
                }
            )
        else:
            out[ctype] = item  # raw_text preserved, component_id stays None
    return out
