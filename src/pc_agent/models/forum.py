from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.enums import (
    CommentType,
    ComponentType,
    ExtractedBy,
    ParseStatus,
    Sentiment,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ForumPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    source: str = "ptt"           # crawler source: ptt, bahamut, ...
    board: str
    author: str
    title: str
    posted_at: datetime           # real event time — must be supplied
    body_text: str
    url: str
    crawled_at: datetime = Field(default_factory=_utcnow)  # system time
    parse_status: ParseStatus = ParseStatus.PENDING


class ForumComment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    post_id: str
    author: str
    commented_at: datetime  # real event time — must be supplied
    text: str
    comment_type: CommentType
    mentioned_component_ids: list[str] = Field(default_factory=list)
    sentiment: Sentiment = Sentiment.UNKNOWN
    has_reasoning: bool = False
    factually_wrong: bool = False


class ExtractedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component_id: str | None = None
    raw_text: str
    price_twd: int | None = Field(default=None, ge=0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ExtractedBuild(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    post_id: str
    budget_twd: int | None = Field(default=None, ge=0)
    usage_label: str | None = None
    items: dict[ComponentType, ExtractedItem]
    extracted_by: ExtractedBy
    schema_valid: bool
