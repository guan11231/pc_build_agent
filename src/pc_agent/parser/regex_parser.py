"""Parser L1 — regex / keyword-based menu extraction.

Reads a ForumPost body line by line, matches lines against the standard
PTT menu labels (English + Chinese), and produces `ExtractedItem` rows with
raw_text and (optionally) price. Component-id resolution happens in L2.

Design choices:
* No LLM. No third-party deps beyond stdlib.
* First match wins per category; later occurrences of the same label are
  treated as commentary, not authoritative.
* If price can't be confidently extracted, leave `price_twd=None` rather
  than guessing.
"""

from __future__ import annotations

import re

from pc_agent.models.enums import ComponentType
from pc_agent.models.forum import ExtractedItem

# Standard PTT-menu labels in order of specificity (longer first to avoid
# 'M' matching 'MB' before the more specific 'MB' label is tried).
_LABELS: dict[ComponentType, tuple[str, ...]] = {
    ComponentType.CPU: ("CPU", "處理器", "中央處理器"),
    ComponentType.GPU: ("GPU", "VGA", "顯示卡", "顯卡"),
    ComponentType.MB: ("MB", "M/B", "主機板", "主板"),
    ComponentType.RAM: ("RAM", "MEM", "記憶體"),
    ComponentType.SSD: ("SSD", "HDD", "儲存", "硬碟", "固態硬碟"),
    ComponentType.PSU: ("PSU", "POWER", "電源", "電源供應器"),
    ComponentType.CASE: ("CASE", "機殼"),
    ComponentType.COOLER: ("COOLER", "散熱器", "散熱"),
}

_PRICE_MIN = 100
_PRICE_MAX = 200_000

# Number forms we accept as a price magnitude — either comma-grouped
# (1,234 / 1,234,567) or a 3–7 digit bare integer.
_NUMBER_RE = r"(\d{1,3}(?:,\d{3})+|\d{3,7})"

# Three disjoint price-tail patterns, tried in priority order. Each anchors
# at the END of the string so we never pick up a number that's part of a
# model code in the middle (e.g. 'i5-14400F').
#
# Critically, a bare 'X-NNNN' (no spaces around the dash) is NOT a price —
# 'i5-13400' is a model number. We require either an explicit currency
# marker or a *space-padded* separator before the number.
_PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\$\s*{_NUMBER_RE}\s*(?:元|TWD)?\s*$"),    # '$6200', '$ 6,200'
    re.compile(rf"{_NUMBER_RE}\s*(?:元|TWD)\s*$"),           # '6200元', '6,200 TWD'
    re.compile(rf"\s[-—=]\s+\$?{_NUMBER_RE}\s*$"),           # ' - 6200', ' = 2,500'
)


def _strip_trailing_separators(s: str) -> str:
    return s.rstrip(" -—\t=:$")


def _extract_price(raw_text: str) -> tuple[str, int | None]:
    """Return (raw_text_without_price, price_or_None).

    A trailing number is treated as a price only when one of the disjoint
    patterns above matches AND the value falls within [_PRICE_MIN, _PRICE_MAX].
    Anything else — including bare model numbers like 'i5-13400' or trailing
    quantity markers like '1' — leaves raw_text untouched and price=None.
    """
    for pattern in _PRICE_PATTERNS:
        m = pattern.search(raw_text)
        if m is None:
            continue
        try:
            value = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if not (_PRICE_MIN <= value <= _PRICE_MAX):
            continue
        cleaned = _strip_trailing_separators(raw_text[: m.start()])
        return cleaned, value
    return raw_text, None


def _match_line_to_category(line: str) -> tuple[ComponentType, str, int | None] | None:
    """Return (ctype, raw_text_without_label_and_price, price_or_None) or None
    if the line doesn't begin with one of the known labels."""
    for ctype, labels in _LABELS.items():
        for label in labels:
            # Allow optional parenthetical clarifier like 'CPU (中央處理器)'.
            pattern = rf"^\s*{re.escape(label)}(?:\s*\([^)]*\))?\s*[:：]\s*(.+?)\s*$"
            m = re.match(pattern, line, re.IGNORECASE)
            if not m:
                continue
            raw = m.group(1).strip()
            if not raw:
                continue
            raw, price = _extract_price(raw)
            return ctype, raw, price
    return None


def extract_items_from_body(body_text: str) -> dict[ComponentType, ExtractedItem]:
    """Layer 1: extract one ExtractedItem per category found in `body_text`.
    Missing categories are simply absent from the result — we do not invent
    placeholders."""
    items: dict[ComponentType, ExtractedItem] = {}
    for raw_line in body_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matched = _match_line_to_category(line)
        if matched is None:
            continue
        ctype, raw_text, price = matched
        if ctype in items:
            continue  # first occurrence wins
        items[ctype] = ExtractedItem(
            component_id=None,
            raw_text=raw_text,
            price_twd=price,
            confidence=0.8,
        )
    return items
