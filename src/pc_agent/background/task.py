"""Background task interface.

A `BackgroundTask` is anything that can be invoked off the recommendation
hot path — typically by an external scheduler (cron / GitHub Actions /
NousResearch Hermes) — to do data maintenance.

Tasks must:
  * declare a stable `task_name` so external dispatchers can target them,
  * report results via a `TaskReport` (pydantic, serialisable),
  * never crash the dispatcher: even unexpected exceptions are converted
    into a TaskReport with `success=False` and the error captured.

This module deliberately knows nothing about Builder / Scoring / Compat /
LLM. The runtime invariant that *background tasks never enter the
recommendation path* is enforced by an import-hygiene test.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskReport(BaseModel):
    """Outcome of a single BackgroundTask.run() invocation."""

    model_config = ConfigDict(extra="forbid")

    task_name: str
    started_at: datetime
    finished_at: datetime
    success: bool
    message: str = ""
    details_json: str | None = None
    errors: list[str] = Field(default_factory=list)


@dataclass
class _TaskOutcome:
    """Internal return type from `BackgroundTask._execute`. Kept out of the
    public surface so subclasses don't reach into report assembly directly."""

    success: bool
    message: str = ""
    details_json: str | None = None
    errors: list[str] = field(default_factory=list)


class BackgroundTask(ABC):
    """Template-method base. Subclasses implement `_execute` and the base
    handles timing, exception catching, and TaskReport assembly so every
    task reports uniformly."""

    @property
    @abstractmethod
    def task_name(self) -> str:
        """Stable id used by dispatchers (cron, Hermes, CronRunner)."""

    @abstractmethod
    def _execute(self) -> _TaskOutcome:
        """Do the work and return an outcome. May raise — the base catches."""

    def run(self) -> TaskReport:
        started_at = _utcnow()
        try:
            outcome = self._execute()
        except Exception as exc:  # noqa: BLE001 — never propagate to dispatcher
            return TaskReport(
                task_name=self.task_name,
                started_at=started_at,
                finished_at=_utcnow(),
                success=False,
                message=f"task crashed: {type(exc).__name__}: {exc}",
                details_json=None,
                errors=[f"unhandled {type(exc).__name__}: {exc}"],
            )
        return TaskReport(
            task_name=self.task_name,
            started_at=started_at,
            finished_at=_utcnow(),
            success=outcome.success,
            message=outcome.message,
            details_json=outcome.details_json,
            errors=list(outcome.errors),
        )


__all__ = ["BackgroundTask", "TaskReport", "_TaskOutcome"]
