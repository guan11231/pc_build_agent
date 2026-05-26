"""CLI smoke test — only verifies `pc-agent --version`."""

from typer.testing import CliRunner

from pc_agent import __version__
from pc_agent.cli.main import app


def test_cli_version_flag_prints_version_and_exits_clean():
    runner = CliRunner()
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0, result.output
    assert __version__ in result.stdout
