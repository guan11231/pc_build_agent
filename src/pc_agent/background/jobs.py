"""Concrete BackgroundTask implementations.

Currently:
  * ForumUpdateTask — wraps the forum update pipeline (crawler → parser
    → reviewer) so cron / Hermes can invoke it without knowing about the
    pipeline internals.
"""

from __future__ import annotations

from pathlib import Path

from pc_agent.background.task import BackgroundTask, _TaskOutcome
from pc_agent.db import Repository
from pc_agent.forum_pipeline import MAX_PAGES, MIN_PAGES, update_forum_data
from pc_agent.parser import DEFAULT_ALIAS_PATH, load_alias_dict
from pc_agent.pricing import (
    CoolPCPriceProvider,
    PriceProvider,
    update_component_prices,
)


class ForumUpdateTask(BackgroundTask):
    """Run the offline forum update pipeline once.

    Reads the alias dict from disk, opens the repository, calls
    `forum_pipeline.update_forum_data`, and converts the resulting
    `PipelineReport` into a `TaskReport`. PipelineReport.errors → task
    failure; an empty error list → task success.
    """

    def __init__(
        self,
        *,
        db_path: str | Path,
        pages: int = 1,
        alias_dict_path: str | Path = DEFAULT_ALIAS_PATH,
        dry_run: bool = False,
    ) -> None:
        self.db_path = str(db_path)
        self.pages = pages
        self.alias_dict_path = str(alias_dict_path)
        self.dry_run = dry_run

    @property
    def task_name(self) -> str:
        return "forum-update"

    def _execute(self) -> _TaskOutcome:
        # Reject obviously bad page counts up-front so the report message
        # is specific to the misconfiguration (rather than a generic
        # ValueError caught by the base class).
        if self.pages < MIN_PAGES or self.pages > MAX_PAGES:
            return _TaskOutcome(
                success=False,
                message=(
                    f"pages must be in [{MIN_PAGES}, {MAX_PAGES}] "
                    f"to keep the crawler polite; got {self.pages}"
                ),
                errors=[f"pages_out_of_range: {self.pages}"],
            )

        alias_dict = load_alias_dict(self.alias_dict_path)
        repo = Repository(self.db_path)
        try:
            pipeline_report = update_forum_data(
                repo,
                pages=self.pages,
                alias_dict=alias_dict,
                dry_run=self.dry_run,
            )
        finally:
            repo.close()

        success = not pipeline_report.errors
        message = (
            f"fetched={pipeline_report.fetched_article_count} "
            f"stored_posts={pipeline_report.stored_post_count} "
            f"stored_comments={pipeline_report.stored_comment_count} "
            f"parsed={pipeline_report.parsed_build_count} "
            f"no_build={pipeline_report.no_build_count} "
            f"failed={pipeline_report.failed_count} "
            f"forum_scores_updated={pipeline_report.forum_score_updated_count} "
            f"skipped={pipeline_report.skipped_count} "
            f"dry_run={pipeline_report.dry_run}"
        )
        return _TaskOutcome(
            success=success,
            message=message,
            details_json=pipeline_report.model_dump_json(),
            errors=list(pipeline_report.errors),
        )


class PriceUpdateTask(BackgroundTask):
    """Refresh component_prices from a PriceProvider.

    Provider is injectable so tests run offline. Without an explicit
    provider, the task constructs a default `CoolPCPriceProvider` (which
    in turn uses the real HTTP fetcher — never invoked from tests).
    """

    def __init__(
        self,
        *,
        db_path: str | Path,
        provider: PriceProvider | None = None,
        component_ids: list[str] | None = None,
        dry_run: bool = False,
    ) -> None:
        self.db_path = str(db_path)
        self._provider = provider
        self.component_ids = list(component_ids) if component_ids else None
        self.dry_run = dry_run

    @property
    def task_name(self) -> str:
        return "price-update"

    def _execute(self) -> _TaskOutcome:
        provider = self._provider or CoolPCPriceProvider()
        repo = Repository(self.db_path)
        try:
            update_report = update_component_prices(
                repo,
                provider,
                component_ids=self.component_ids,
                dry_run=self.dry_run,
            )
        finally:
            repo.close()

        success = not update_report.errors
        message = (
            f"provider={update_report.provider_name} "
            f"fetched_listings={update_report.fetched_listings_count} "
            f"processed={update_report.components_processed} "
            f"matched={update_report.matched_count} "
            f"unmatched={update_report.unmatched_count} "
            f"upserted={update_report.upserted_count} "
            f"dry_run={update_report.dry_run}"
        )
        return _TaskOutcome(
            success=success,
            message=message,
            details_json=update_report.model_dump_json(),
            errors=list(update_report.errors),
        )


__all__ = ["ForumUpdateTask", "PriceUpdateTask"]
