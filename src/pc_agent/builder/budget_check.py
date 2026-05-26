"""Budget evaluation primitives used by the greedy builder.

  total_price > budget                   → hard violation; caller must downgrade.
  total_price < budget × 0.85            → low utilisation:
      gaming → spec allows an optional upgrade attempt (skipped in MVP);
      office → accept, flag LOW_UTILIZATION.
  budget * 0.85 ≤ total_price ≤ budget   → on-target.
"""

from pc_agent.models.enums import BudgetWarning, Usage

LOW_UTILIZATION_FLOOR = 0.85


def is_over_budget(total_price_twd: int, budget_twd: int) -> bool:
    return total_price_twd > budget_twd


def is_low_utilization(total_price_twd: int, budget_twd: int) -> bool:
    if budget_twd <= 0:
        return False
    return total_price_twd < budget_twd * LOW_UTILIZATION_FLOOR


def budget_warning_for(
    total_price_twd: int, budget_twd: int, usage: Usage
) -> BudgetWarning:
    if is_over_budget(total_price_twd, budget_twd):
        return BudgetWarning.OVER_BUDGET
    if is_low_utilization(total_price_twd, budget_twd):
        # Both gaming and office surface LOW_UTILIZATION here.
        # Whether gaming additionally attempts an upgrade is an orchestration
        # concern handled in greedy.py (MVP skips the upgrade attempt).
        return BudgetWarning.LOW_UTILIZATION
    return BudgetWarning.NONE


__all__ = [
    "LOW_UTILIZATION_FLOOR",
    "budget_warning_for",
    "is_low_utilization",
    "is_over_budget",
    "Usage",
]
