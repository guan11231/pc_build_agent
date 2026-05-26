"""Forum-score factor: caps social signal at 0.20 of the total via the aggregator.

* No ForumScore, or evidence_count == 0 → 0.5 (neutral, not penalising).
* Otherwise base = ForumScore.final_forum_score.
* If controversy_score > 0.7, apply a linear penalty that scales from 1.0 at
  controversy=0.7 down to 0.5 at controversy=1.0 — never to zero.
"""

from pc_agent.models.scoring import ForumScore

_NEUTRAL = 0.5
_CONTROVERSY_THRESHOLD = 0.7
_CONTROVERSY_FLOOR_MULT = 0.5  # at controversy=1.0, multiplier is 0.5


def forum_score(fs: ForumScore | None) -> float:
    if fs is None or fs.evidence_count == 0:
        return _NEUTRAL

    base = fs.final_forum_score  # ForumScore model guarantees [0, 1]
    if fs.controversy_score > _CONTROVERSY_THRESHOLD:
        excess = (fs.controversy_score - _CONTROVERSY_THRESHOLD) / (1.0 - _CONTROVERSY_THRESHOLD)
        multiplier = 1.0 - (1.0 - _CONTROVERSY_FLOOR_MULT) * excess
        return base * multiplier
    return base
