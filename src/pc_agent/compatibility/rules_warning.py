"""Warning / not-verified rules W1~W5.

MVP stubs: each rule always returns status=NOT_VERIFIED, severity=WARNING.
They appear in the report so Explainer can surface the unverified caveats
to the user, but they never block a recommendation.
"""

from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityCheck
from pc_agent.models.enums import RuleSeverity, RuleStatus


def _not_verified(rule_id: str, rule_name: str, message: str) -> CompatibilityCheck:
    return CompatibilityCheck(
        rule_id=rule_id,
        rule_name=rule_name,
        status=RuleStatus.NOT_VERIFIED,
        severity=RuleSeverity.WARNING,
        message=message,
        related_components=[],
    )


def check_w1_gpu_length_case_clearance(build: Build) -> CompatibilityCheck:
    return _not_verified(
        "W1",
        "gpu_length_case_clearance",
        "GPU length vs case clearance not verified in MVP.",
    )


def check_w2_cooler_height_case_clearance(build: Build) -> CompatibilityCheck:
    return _not_verified(
        "W2",
        "cooler_height_case_clearance",
        "Cooler height vs case clearance not verified in MVP.",
    )


def check_w3_cooler_tdp_capacity(build: Build) -> CompatibilityCheck:
    return _not_verified(
        "W3",
        "cooler_tdp_capacity",
        "Cooler TDP capacity vs CPU TDP not verified in MVP.",
    )


def check_w4_m2_slot_count(build: Build) -> CompatibilityCheck:
    return _not_verified(
        "W4",
        "m2_slot_count",
        "M.2 slot count vs installed SSDs not verified in MVP.",
    )


def check_w5_psu_connector_match(build: Build) -> CompatibilityCheck:
    return _not_verified(
        "W5",
        "psu_connector_match",
        "PSU connector match (e.g. 12VHPWR) vs GPU not verified in MVP.",
    )


WARNING_RULES = [
    check_w1_gpu_length_case_clearance,
    check_w2_cooler_height_case_clearance,
    check_w3_cooler_tdp_capacity,
    check_w4_m2_slot_count,
    check_w5_psu_connector_match,
]
