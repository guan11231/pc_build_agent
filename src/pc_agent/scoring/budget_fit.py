"""Budget-fit score: peaks at price == category target, penalises overspend
more sharply than underspend.

  ratio = price / target
  ratio == 1.0           → 1.00
  ratio == 0.5 (under)   → 0.75
  ratio == 0   (free)    → 0.50
  ratio == 1.5 (over)    → 0.50
  ratio == 2.0 (over)    → 0.33

Missing inputs → 0.5 (neutral).
"""

_NEUTRAL = 0.5


def budget_fit_score(price_twd: int | None, target_budget_twd: int | None) -> float:
    if price_twd is None or target_budget_twd is None or target_budget_twd <= 0:
        return _NEUTRAL
    if price_twd <= 0:
        return _NEUTRAL  # free/zero price is informationally neutral

    ratio = price_twd / target_budget_twd
    if ratio <= 1.0:
        # Under or at budget — softly reward being closer to target.
        return 0.5 + 0.5 * ratio
    # Over budget — sharper penalty.
    over = ratio - 1.0
    return 1.0 / (1.0 + 2.0 * over)
