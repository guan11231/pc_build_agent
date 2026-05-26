from __future__ import annotations

from pathlib import Path

import typer
from pydantic import ValidationError

from pc_agent import __version__
from pc_agent.agents import UserProxyError, parse
from pc_agent.agents.explainer import render_text
from pc_agent.db.repository import Repository
from pc_agent.models.requirement import UserRequirement
from pc_agent.orchestrator import OrchestratorError

app = typer.Typer(add_completion=False, help="PC Builder AI Agent")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def _main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    if ctx.invoked_subcommand is None and not version:
        typer.echo(ctx.get_help())


@app.command()
def recommend(
    db: Path = typer.Option(
        ...,
        "--db",
        exists=True,
        readable=True,
        help="Path to the seeded SQLite database (run scripts/seed_db.py first).",
    ),
    requirement_json: str | None = typer.Option(
        None,
        "--requirement-json",
        help='Inline JSON, e.g. \'{"budget_twd":50000,"usage":"gaming","raw_input":"..."}\'.',
    ),
    requirement_file: Path | None = typer.Option(
        None,
        "--requirement-file",
        help="Path to a JSON file containing a UserRequirement.",
    ),
    requirement_text: str | None = typer.Option(
        None,
        "--requirement-text",
        help='Natural-language request, e.g. "預算 50000，主要玩 2K 遊戲，希望安靜一點".',
    ),
    llm_explainer: bool = typer.Option(
        False,
        "--llm-explainer",
        help=(
            "Use an OpenAI-compatible LLM (via LOCAL_LLM_* env vars) for the "
            "summary. Falls back to the rule-based explainer on any failure "
            "or missing env config — never crashes."
        ),
    ),
) -> None:
    """Generate a recommendation from a UserRequirement."""

    requirement = _resolve_requirement(
        requirement_json, requirement_file, requirement_text
    )

    llm_client = _maybe_make_llm_client(llm_explainer)

    repo = Repository(db)
    try:
        report = _orchestrate(requirement, repo, llm_client=llm_client)
    finally:
        repo.close()

    typer.echo(render_text(report))


# ---------------------------------------------------------------------------
# Input resolution (split out for testability)
# ---------------------------------------------------------------------------

def _resolve_requirement(
    requirement_json: str | None,
    requirement_file: Path | None,
    requirement_text: str | None,
) -> UserRequirement:
    sources = {
        "--requirement-json": requirement_json,
        "--requirement-file": requirement_file,
        "--requirement-text": requirement_text,
    }
    provided = [k for k, v in sources.items() if v is not None]

    if not provided:
        typer.echo(
            "Provide exactly one of --requirement-json, --requirement-file, "
            "or --requirement-text.",
            err=True,
        )
        raise typer.Exit(code=2)

    if len(provided) > 1:
        typer.echo(
            f"Provide only one requirement source; got: {', '.join(provided)}.",
            err=True,
        )
        raise typer.Exit(code=2)

    if requirement_text is not None:
        try:
            return parse(requirement_text)
        except UserProxyError as exc:
            typer.echo(f"Cannot interpret request: {exc}", err=True)
            raise typer.Exit(code=2) from exc

    if requirement_file is not None:
        if not requirement_file.exists():
            typer.echo(f"Requirement file not found: {requirement_file}", err=True)
            raise typer.Exit(code=2)
        raw_json = requirement_file.read_text(encoding="utf-8")
    else:
        assert requirement_json is not None
        raw_json = requirement_json

    try:
        return UserRequirement.model_validate_json(raw_json)
    except ValidationError as exc:
        typer.echo(f"Invalid UserRequirement JSON:\n{exc}", err=True)
        raise typer.Exit(code=2) from exc


def _orchestrate(requirement: UserRequirement, repo: Repository, *, llm_client=None):
    from pc_agent.orchestrator import recommend as _recommend

    try:
        return _recommend(requirement, repo, llm_client=llm_client)
    except OrchestratorError as exc:
        typer.echo(f"Recommendation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _make_llm_client():
    """Construct the LLM client from environment. Tests can monkey-patch
    this hook to inject a fake client without touching env vars."""
    from pc_agent.llm import LLMConfig, OpenAICompatibleLLMClient

    return OpenAICompatibleLLMClient(LLMConfig.from_env())


def _maybe_make_llm_client(enabled: bool):
    """Build the LLM client when --llm-explainer is set. On any failure,
    print a warning and return None — the orchestrator will then use the
    rule-based explainer."""
    if not enabled:
        return None
    try:
        return _make_llm_client()
    except Exception as exc:  # noqa: BLE001
        typer.echo(
            f"warning: LLM client unavailable ({exc}); "
            "falling back to rule-based explainer.",
            err=True,
        )
        return None


if __name__ == "__main__":
    app()
