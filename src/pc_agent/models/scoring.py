from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.component import Component


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ForumScore(BaseModel):
    """Six-factor breakdown so the system can distinguish 'no one talks about it'
    from 'lots of talk but divided opinion'."""

    model_config = ConfigDict(extra="forbid")

    component_id: str
    positive_score: float = Field(ge=0.0, le=1.0)
    negative_score: float = Field(ge=0.0, le=1.0)
    controversy_score: float = Field(ge=0.0, le=1.0)
    evidence_count: int = Field(ge=0)
    recency_score: float = Field(ge=0.0, le=1.0)
    final_forum_score: float = Field(ge=0.0, le=1.0)
    computed_at: datetime = Field(default_factory=_utcnow)  # system time


class ScoredComponent(BaseModel):
    """A component with its five-factor breakdown ready for Builder."""

    model_config = ConfigDict(extra="forbid")

    component: Component
    value_score: float = Field(ge=0.0, le=1.0)
    usage_match_score: float = Field(ge=0.0, le=1.0)
    forum_score: float = Field(ge=0.0, le=1.0)
    budget_fit_score: float = Field(ge=0.0, le=1.0)
    preference_match_score: float = Field(ge=0.0, le=1.0)
    total_score: float = Field(ge=0.0, le=1.0)
