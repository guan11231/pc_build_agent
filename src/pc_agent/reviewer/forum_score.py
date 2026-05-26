"""ForumScore aggregation from a list of CommentMentions.

The six-factor breakdown (per spec):

  positive_score    Σ positive contributions, saturated to [0, 1].
  negative_score    Σ |negative contributions|, saturated to [0, 1].
  controversy_score min/max ratio of the two — high when both sides loud.
  evidence_count    distinct posts that mentioned this component.
  recency_score     freshest mention's recency weight.
  final_forum_score [0, 1] blend that combines the above with confidence
                    (5+ posts) and a controversy penalty.

Saturation curve: x / (x + K) so an arbitrary number of weighted
contributions still maps cleanly into [0, 1]. K is tuned so ~2 high-
quality comments push the score above 0.5.
"""

from __future__ import annotations

from datetime import datetime

from pc_agent.models.scoring import ForumScore
from pc_agent.reviewer.comment_analysis import (
    CommentMention,
    recency_weight,
)

# Saturation constant. With max contribution per comment ≈ 1.5
# (positive, fresh, has_reasoning, not_subjective), K=3 means two such
# comments give positive_score = 3/(3+3) = 0.5; five → 7.5/10.5 ≈ 0.71.
_SATURATION_K = 3.0
_EPSILON = 1e-6
_EVIDENCE_CONFIDENCE_FLOOR = 5  # 5+ posts → full confidence
_NEUTRAL_FINAL_SCORE = 0.5


def _clip(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def compute_forum_score_for_component(
    component_id: str,
    mentions: list[CommentMention],
    *,
    now: datetime,
) -> ForumScore:
    """Build the ForumScore for a single component.

    Empty `mentions` returns a neutral score (final_forum_score=0.5,
    evidence_count=0). Otherwise applies the saturation + confidence +
    controversy + recency blend documented in the module header.
    """
    if not mentions:
        return ForumScore(
            component_id=component_id,
            positive_score=0.0,
            negative_score=0.0,
            controversy_score=0.0,
            evidence_count=0,
            recency_score=0.5,
            final_forum_score=_NEUTRAL_FINAL_SCORE,
            computed_at=now,
        )

    positives_raw = 0.0
    negatives_raw = 0.0
    max_recency = 0.0
    post_ids: set[str] = set()

    for m in mentions:
        contribution = m.contribution(now=now)
        if contribution > 0:
            positives_raw += contribution
        elif contribution < 0:
            negatives_raw += -contribution
        rec = recency_weight(m.when, now=now)
        if rec > max_recency:
            max_recency = rec
        post_ids.add(m.post_id)

    positive_score = positives_raw / (positives_raw + _SATURATION_K) if positives_raw > 0 else 0.0
    negative_score = negatives_raw / (negatives_raw + _SATURATION_K) if negatives_raw > 0 else 0.0

    controversy_score = (
        min(positive_score, negative_score)
        / max(positive_score, negative_score, _EPSILON)
    )

    evidence_count = len(post_ids)

    # Final blend.
    raw = positive_score - negative_score
    confidence = min(1.0, evidence_count / _EVIDENCE_CONFIDENCE_FLOOR)
    controversy_penalty = 1.0 - 0.5 * controversy_score
    recency_factor = 0.5 + 0.5 * max_recency
    final_raw = raw * confidence * controversy_penalty * recency_factor
    # Map signed final from [-1, 1] into [0, 1] then clamp.
    final = _clip(0.5 + 0.5 * final_raw)

    return ForumScore(
        component_id=component_id,
        positive_score=_clip(positive_score),
        negative_score=_clip(negative_score),
        controversy_score=_clip(controversy_score),
        evidence_count=evidence_count,
        recency_score=_clip(max_recency),
        final_forum_score=final,
        computed_at=now,
    )


__all__ = ["compute_forum_score_for_component"]
