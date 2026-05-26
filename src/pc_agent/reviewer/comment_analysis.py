"""Rule-based comment analysis for the Reviewer Agent.

Pure functions only — no LLM, no network, no DB. Each function takes a
plain string (and optionally a CommentType) and returns a small primitive
that the score aggregator combines.

Design choice for *mixed* sentiment:
  When a comment text contains BOTH positive and negative keywords, we
  return Sentiment.NEUTRAL. The existing Sentiment enum has no MIXED
  value, and adding one would ripple through downstream consumers
  unnecessarily; NEUTRAL also gives the right scoring behaviour (the
  contribution is 0, so positive_score and negative_score both stay
  unaffected by an inconclusive comment).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from pc_agent.models.component import Component
from pc_agent.models.enums import CommentType, Sentiment
from pc_agent.models.forum import ExtractedItem

# ---------------------------------------------------------------------------
# Keyword tables — kept as frozensets so we can stress-check them in tests.
# ---------------------------------------------------------------------------

NEGATIVE_KEYWORDS: frozenset[str] = frozenset(
    {
        "不推", "爛", "盤", "太貴", "不穩", "雷", "爆", "問題",
        "不建議", "散熱差", "供電差", "燒",
    }
)

POSITIVE_KEYWORDS: frozenset[str] = frozenset(
    {
        "推", "可以", "划算", "CP", "穩", "便宜", "不錯", "夠用", "香",
    }
)

REASONING_KEYWORDS: frozenset[str] = frozenset(
    {
        "因為", "價格", "CP", "效能", "溫度", "功耗", "瓦", "保固",
        "相容", "BIOS", "供電", "散熱", "噪音", "庫存",
    }
)

SUBJECTIVITY_KEYWORDS: frozenset[str] = frozenset(
    {
        "信仰", "品牌信仰", "無腦", "笑死", "直上 4090", "直上4090",
        "不如直上", "反串", "玩笑",
    }
)

# Heuristic threshold for the "bare N卡 / A卡 chant" subjectivity rule.
# Comments shorter than this with only a card-faction mention and no
# reasoning are flagged subjective.
_CARD_CHANT_MAX_LEN = 15
_CARD_CHANT_PATTERN = re.compile(r"[NnAa]\s*卡")


# ---------------------------------------------------------------------------
# Atomic analysers
# ---------------------------------------------------------------------------

def has_reasoning(text: str) -> bool:
    """True when the text contains at least one reasoning keyword."""
    if not text:
        return False
    return any(k in text for k in REASONING_KEYWORDS)


def is_subjective(text: str) -> bool:
    """True for jokes, brand chants without reasoning, or '直上 4090'-style
    impulse-buy quips."""
    if not text:
        return False
    if any(k in text for k in SUBJECTIVITY_KEYWORDS):
        return True
    # Bare card-faction chant in a short comment with no reasoning.
    if _CARD_CHANT_PATTERN.search(text) and not has_reasoning(text):
        if len(text.strip()) <= _CARD_CHANT_MAX_LEN:
            return True
    return False


def analyze_sentiment(text: str, comment_type: CommentType | None) -> Sentiment:
    """Combine keyword scan with the PTT push/boo/arrow tag.

    Implementation note: NEGATIVE_KEYWORDS contains compound forms such as
    '不推' that LITERALLY include a positive substring ('推'). To avoid a
    spurious 'mixed' verdict we strip negative-keyword occurrences from
    the text before scanning for positives. So '不推這顆' counts only as
    negative; '推但太貴' still counts as mixed.

    Priority order (most specific first):
      1. Negative keyword present and no positive keyword in residue → NEGATIVE.
      2. Positive keyword in residue and no negative keyword → POSITIVE.
      3. Both polarity classes present → NEUTRAL (mixed signal).
      4. No keywords: fall back to comment tag (推 → POS, 噓 → NEG, → → NEU).
    """
    text = text or ""
    neg_hits = [k for k in NEGATIVE_KEYWORDS if k in text]
    text_for_pos = text
    for k in neg_hits:
        text_for_pos = text_for_pos.replace(k, "")
    pos_hits = [k for k in POSITIVE_KEYWORDS if k in text_for_pos]
    has_neg = bool(neg_hits)
    has_pos = bool(pos_hits)

    if has_neg and not has_pos:
        return Sentiment.NEGATIVE
    if has_pos and not has_neg:
        return Sentiment.POSITIVE
    if has_neg and has_pos:
        return Sentiment.NEUTRAL  # mixed → effectively zero contribution
    if comment_type == CommentType.PUSH:
        return Sentiment.POSITIVE
    if comment_type == CommentType.BOO:
        return Sentiment.NEGATIVE
    return Sentiment.NEUTRAL


# ---------------------------------------------------------------------------
# Weights
# ---------------------------------------------------------------------------

def recency_weight(when: datetime | None, *, now: datetime) -> float:
    """7-day buckets: 1.0 / 0.7 / 0.4 / 0.2; missing timestamp → 0.5."""
    if when is None:
        return 0.5
    delta = now - when
    days = max(0, delta.days)
    if days <= 7:
        return 1.0
    if days <= 30:
        return 0.7
    if days <= 90:
        return 0.4
    return 0.2


def specificity_weight(has_reasoning_flag: bool) -> float:
    return 1.5 if has_reasoning_flag else 0.5


def subjectivity_weight(subjective: bool) -> float:
    return 0.3 if subjective else 1.0


# ---------------------------------------------------------------------------
# Component-mention detection
# ---------------------------------------------------------------------------

_MIN_ALIAS_LEN = 2  # block "i", "X" etc. from being treated as aliases


def detect_mentions(
    text: str,
    *,
    components: list[Component],
    alias_dict: dict[str, str] | None = None,
    build_items: dict | None = None,
) -> set[str]:
    """Return the set of component_ids this comment likely refers to.

    Sources, all merged into one (alias → component_id) lookup table:
      * `alias_dict`        : the curated YAML alias table.
      * `component.model`   : canonical model string per component.
      * `component.aliases` : alternative names declared on the component.
      * `build_items`       : the post's extracted-build raw_texts, mapped
                              to the component_id the parser already
                              assigned. Adds post-specific context aliases.

    Matching is case-insensitive substring; longest aliases are processed
    first so 'Ryzen 5 7500F' wins over 'R5'. Aliases shorter than two
    characters are ignored.
    """
    if not text:
        return set()
    text_lower = text.lower()

    table: dict[str, str] = {}

    if alias_dict:
        for raw_alias, cid in alias_dict.items():
            table[str(raw_alias).lower()] = cid

    for comp in components:
        table[comp.model.lower()] = comp.id
        for alias in comp.aliases:
            table[str(alias).lower()] = comp.id

    if build_items:
        for item in build_items.values():
            if isinstance(item, ExtractedItem) and item.component_id and item.raw_text:
                table[item.raw_text.lower()] = item.component_id

    mentioned: set[str] = set()
    for alias in sorted(table.keys(), key=len, reverse=True):
        if len(alias) < _MIN_ALIAS_LEN:
            continue
        if alias in text_lower:
            mentioned.add(table[alias])
    return mentioned


# ---------------------------------------------------------------------------
# CommentMention bundle
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CommentMention:
    """Everything the score aggregator needs about one comment-mention.

    A single comment may produce multiple CommentMentions, one per
    component_id matched in `detect_mentions`.
    """

    post_id: str
    comment_id: str
    when: datetime | None
    sentiment: Sentiment
    has_reasoning: bool
    subjective: bool

    @property
    def base(self) -> int:
        if self.sentiment is Sentiment.POSITIVE:
            return 1
        if self.sentiment is Sentiment.NEGATIVE:
            return -1
        return 0

    def contribution(self, *, now: datetime) -> float:
        return (
            self.base
            * recency_weight(self.when, now=now)
            * specificity_weight(self.has_reasoning)
            * subjectivity_weight(self.subjective)
        )


# Re-exported for callers that need to age-decay independently.
__all__ = [
    "CommentMention",
    "NEGATIVE_KEYWORDS",
    "POSITIVE_KEYWORDS",
    "REASONING_KEYWORDS",
    "SUBJECTIVITY_KEYWORDS",
    "analyze_sentiment",
    "detect_mentions",
    "has_reasoning",
    "is_subjective",
    "recency_weight",
    "specificity_weight",
    "subjectivity_weight",
]


# Imported lazily by callers; here for IDE help.
_ = timedelta
