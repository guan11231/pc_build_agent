"""Minimal task dispatcher.

`CronRunner` is intentionally tiny — it's a name→task registry plus a
`run(task_name)` method. No scheduling, no retry policy, no priority
queue. Scheduling is delegated to an external system (cron, systemd
timers, GitHub Actions, NousResearch Hermes).

This keeps the surface that Hermes / cron must understand to just two
methods: `register(task)` and `run(task_name)`.
"""

from __future__ import annotations

from pc_agent.background.task import BackgroundTask, TaskReport


class CronRunner:
    def __init__(self) -> None:
        self._tasks: dict[str, BackgroundTask] = {}

    def register(self, task: BackgroundTask) -> None:
        if task.task_name in self._tasks:
            raise ValueError(
                f"task {task.task_name!r} is already registered"
            )
        self._tasks[task.task_name] = task

    def list_tasks(self) -> list[str]:
        return sorted(self._tasks.keys())

    def has_task(self, task_name: str) -> bool:
        return task_name in self._tasks

    def run(self, task_name: str) -> TaskReport:
        if task_name not in self._tasks:
            raise KeyError(
                f"unknown task {task_name!r}; registered: {self.list_tasks()}"
            )
        return self._tasks[task_name].run()


__all__ = ["CronRunner"]
