"""Aggregate the five sub-scores into a single ScoredComponent.

Weights are fixed per the spec:
  value_score            0.35
  usage_match_score      0.25
  forum_score            0.20
  budget_fit_score       0.15
  preference_match_score 0.05

Sum is 1.0, so total_score stays in [0, 1] when every sub-score is in [0, 1].
"""

from types import MappingProxyType

from pc_agent.models.component import Component
from pc_agent.models.requirement import UserRequirement
from pc_agent.models.scoring import ForumScore, ScoredComponent
from pc_agent.scoring.budget_fit import budget_fit_score
from pc_agent.scoring.forum_score import forum_score
from pc_agent.scoring.preference_match import preference_match_score
from pc_agent.scoring.usage_match import usage_match_score
from pc_agent.scoring.value_score import value_score

WEIGHTS: MappingProxyType[str, float] = MappingProxyType(
    {
        "value": 0.35,
        "usage_match": 0.25,
        "forum": 0.20,
        "budget_fit": 0.15,
        "preference_match": 0.05,
    }
)


def aggregate_score(
    *,
    component: Component,
    requirement: UserRequirement,
    forum_score_obj: ForumScore | None = None,
    target_budget_twd: int | None = None,
    price_override_twd: int | None = None,
) -> ScoredComponent:
    price = price_override_twd if price_override_twd is not None else component.seed_price_twd
    v = value_score(component, price)
    u = usage_match_score(component, requirement)
    f = forum_score(forum_score_obj)
    b = budget_fit_score(price, target_budget_twd)
    p = preference_match_score(component, requirement)

    total = (
        WEIGHTS["value"] * v
        + WEIGHTS["usage_match"] * u
        + WEIGHTS["forum"] * f
        + WEIGHTS["budget_fit"] * b
        + WEIGHTS["preference_match"] * p
    )
    # Defensive clamp: numerical noise around 0/1 boundaries.
    total = max(0.0, min(1.0, total))

    return ScoredComponent(
        component=component,
        value_score=v,
        usage_match_score=u,
        forum_score=f,
        budget_fit_score=b,
        preference_match_score=p,
        total_score=total,
    )
