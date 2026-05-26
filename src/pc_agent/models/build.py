from pydantic import BaseModel, ConfigDict, Field

from pc_agent.models.component import Component
from pc_agent.models.enums import BudgetWarning, ComponentType, CoolerStatus, GpuMode


class Build(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: dict[ComponentType, Component | None]
    gpu_mode: GpuMode
    cooler_status: CoolerStatus
    total_price_twd: int = Field(ge=0)
    budget_utilization: float = Field(ge=0.0, le=1.0)
    budget_warning: BudgetWarning = BudgetWarning.NONE
    # Free-text trail of upgrade-pass decisions (empty for non-gaming builds
    # or when no upgrade was attempted). Optional, defaults to empty list.
    upgrade_notes: list[str] = Field(default_factory=list)
