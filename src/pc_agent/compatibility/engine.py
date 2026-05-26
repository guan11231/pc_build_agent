"""Compatibility engine.

Runs every critical rule (R1~R6) and every warning rule (W1~W5) against a
`Build` and aggregates the results into a `CompatibilityReport`. No rule may
crash on a missing component — the rule itself returns a critical fail in
that case.
"""

from pc_agent.compatibility.rules_critical import CRITICAL_RULES
from pc_agent.compatibility.rules_warning import WARNING_RULES
from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityReport
from pc_agent.models.enums import RuleSeverity, RuleStatus


def check_build(build: Build) -> CompatibilityReport:
    checks = [rule(build) for rule in CRITICAL_RULES]
    checks.extend(rule(build) for rule in WARNING_RULES)

    has_critical_error = any(
        c.severity == RuleSeverity.CRITICAL and c.status == RuleStatus.FAIL
        for c in checks
    )
    has_warning = any(
        c.status in (RuleStatus.WARNING, RuleStatus.NOT_VERIFIED) for c in checks
    )
    not_verified_count = sum(1 for c in checks if c.status == RuleStatus.NOT_VERIFIED)

    return CompatibilityReport(
        checks=checks,
        has_critical_error=has_critical_error,
        has_warning=has_warning,
        not_verified_count=not_verified_count,
    )
