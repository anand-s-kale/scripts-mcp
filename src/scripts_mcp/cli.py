"""CLI entry point for scripts-mcp."""

import typer

from scripts_mcp import __version__

app = typer.Typer(
    name="scripts-mcp",
    help="Local self-growing script library MCP server.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """Local self-growing script library MCP server."""


@app.command()
def version() -> None:
    """Print the scripts-mcp version."""
    typer.echo(f"scripts-mcp {__version__}")
