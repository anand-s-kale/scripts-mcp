"""Tests for the scripts-mcp CLI."""

from typer.testing import CliRunner

from scripts_mcp import __version__
from scripts_mcp.cli import app

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "scripts-mcp" in result.stdout


def test_cli_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout
