from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.build import Build
from pc_agent.models.compatibility import CompatibilityReport
from pc_agent.models.enums import ComponentType, EvidenceSourceType, SelectionNote
from pc_agent.models.requirement import UserRequirement


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: EvidenceSourceType
    source_ref: str | None = None
    snippet: str | None = None
    weight: float = Field(ge=0.0, le=1.0)
    timestamp: datetime | None = None  # real event time, no default


class RecommendationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_requirement: UserRequirement
    build: Build
    compatibility: CompatibilityReport
    per_item_explanation: dict[ComponentType, str]
    overall_summary: str
    evidences: dict[ComponentType, list[Evidence]]
    budget_message: str | None = None
    selection_notes: dict[ComponentType, SelectionNote]
    generated_at: datetime = Field(default_factory=_utcnow)  # system time
