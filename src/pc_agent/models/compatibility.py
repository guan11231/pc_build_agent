from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.enums import RuleSeverity, RuleStatus


class CompatibilityCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str
    rule_name: str
    status: RuleStatus
    severity: RuleSeverity
    message: str
    related_components: list[str] = Field(default_factory=list)


class CompatibilityReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    build_id: str | None = None  # builds are usually ephemeral
    checks: list[CompatibilityCheck]
    has_critical_error: bool
    has_warning: bool
    not_verified_count: int = Field(ge=0)
