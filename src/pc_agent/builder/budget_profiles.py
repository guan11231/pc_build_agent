"""Backwards-compat re-export.

The canonical home for budget-profile data and gpu_mode derivation is
`pc_agent.profiles`, so non-Builder consumers can use it without depending
on the Builder package. This module continues to expose the same names for
existing callers (and pc_agent.builder.__init__).
"""

from pc_agent.profiles import (
    GAMING_BUFFER,
    GAMING_PROFILE,
    OFFICE_DGPU_BUFFER,
    OFFICE_DGPU_PROFILE,
    OFFICE_IGPU_BUFFER,
    OFFICE_IGPU_PROFILE,
    category_target_twd,
    get_budget_profile,
)

__all__ = [
    "GAMING_BUFFER",
    "GAMING_PROFILE",
    "OFFICE_DGPU_BUFFER",
    "OFFICE_DGPU_PROFILE",
    "OFFICE_IGPU_BUFFER",
    "OFFICE_IGPU_PROFILE",
    "category_target_twd",
    "get_budget_profile",
]
