"""Import-light CLI entry point for scripts-mcp."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from scripts_mcp import __version__

app = typer.Typer(
    name="scripts-mcp",
    help="Local self-growing script library MCP server.",
    no_args_is_help=True,
)
hook_app = typer.Typer(name="hook", help="Claude Code hook handlers.", no_args_is_help=True)
eval_app = typer.Typer(name="eval", help="Retrieval and token evaluations.", no_args_is_help=True)
app.add_typer(hook_app, name="hook")
app.add_typer(eval_app, name="eval")


@app.callback()
def main() -> None:
    """Local self-growing script library MCP server."""


@app.command()
def version() -> None:
    """Print the scripts-mcp version."""
    typer.echo(f"scripts-mcp {__version__}")


@app.command()
def serve() -> None:
    """Start the MCP stdio server."""
    from scripts_mcp.server import run_stdio_server

    run_stdio_server()


@app.command()
def ingest(
    folder: Annotated[Path, typer.Argument(help="Folder of scripts to ingest.")],
    trust: Annotated[str, typer.Option(help="Initial trust state: inbox or trusted.")] = "inbox",
) -> None:
    """Bulk-load scripts from a folder into the library."""
    from scripts_mcp.config import Config
    from scripts_mcp.db import connect, init_schema
    from scripts_mcp.ingest import ingest_folder

    cfg = Config()
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    try:
        init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
        results = ingest_folder(conn, cfg, folder, trust=trust)
        for res in results:
            typer.echo(f"[{res.status}] {res.id or '-'} - {res.reason}")
    finally:
        conn.close()


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Task description to search for.")],
    language: Annotated[str | None, typer.Option(help="Filter by language.")] = None,
    collection: Annotated[str | None, typer.Option(help="Filter by collection.")] = None,
    top_k: Annotated[int, typer.Option(help="Max hits to return.")] = 3,
    include_inbox: Annotated[bool, typer.Option(help="Include inbox scripts.")] = False,
    mode: Annotated[
        str | None, typer.Option(help="agent | bm25 | vector | hybrid | hybrid+rerank")
    ] = None,
) -> None:
    """Search the script library from the command line."""
    from scripts_mcp.config import Config
    from scripts_mcp.db import connect, init_schema
    from scripts_mcp.search import find_scripts

    cfg = Config()
    conn = connect(cfg.db_path)
    try:
        init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
        res = find_scripts(
            conn,
            cfg,
            query,
            language=language,
            collection=collection,
            top_k=top_k,
            include_inbox=include_inbox,
            mode=mode,  # type: ignore[arg-type]
        )
        typer.echo(res.model_dump_json(indent=2))
    finally:
        conn.close()


@app.command()
def reindex() -> None:
    """Re-chunk and re-embed all scripts using the configured embedding model."""
    from scripts_mcp.config import Config
    from scripts_mcp.db import connect, init_schema
    from scripts_mcp.ingest import reindex_library

    cfg = Config()
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    try:
        init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
        count = reindex_library(conn, cfg)
        typer.echo(f"Reindexed {count} scripts with {cfg.embed_model} ({cfg.embed_dims}d).")
    finally:
        conn.close()


@app.command("rebuild-index")
def rebuild_index() -> None:
    """Rebuild index.db from library/*/*/meta.json mirrors on disk."""
    from scripts_mcp.config import Config
    from scripts_mcp.ingest import rebuild_index_from_disk

    cfg = Config()
    count = rebuild_index_from_disk(cfg)
    typer.echo(f"Rebuilt index.db from disk for {count} scripts.")


@eval_app.command("retrieval")
def eval_retrieval(
    configs: Annotated[str, typer.Option(help="all or comma-separated config names.")] = "all",
    jsonl: Annotated[Path, typer.Option(help="Path to retrieval.jsonl.")] = Path(
        "evals/retrieval.jsonl"
    ),
    fixtures: Annotated[Path, typer.Option(help="Path to fixture scripts.")] = Path(
        "tests/fixtures/scripts"
    ),
    output: Annotated[Path | None, typer.Option(help="Output Markdown path.")] = None,
) -> None:
    """Run retrieval evaluation across search configurations."""
    from scripts_mcp.evals.retrieval import format_eval_markdown, run_retrieval_eval

    results, report_path = run_retrieval_eval(
        jsonl_path=jsonl,
        fixtures_dir=fixtures,
        configs=configs,
        out_path=output,
    )
    from scripts_mcp.config import Config

    typer.echo(format_eval_markdown(results, Config().min_score))
    typer.echo(f"Saved report to {report_path}")


@eval_app.command("tokens")
def eval_tokens(
    transcripts: Annotated[Path, typer.Option(help="Directory of Claude Code JSONL transcripts.")],
) -> None:
    """Summarize token usage from Claude Code session transcripts."""
    from scripts_mcp.evals.tokens import summarize_transcripts

    typer.echo(summarize_transcripts(transcripts))


@app.command()
def curate(
    step: Annotated[str | None, typer.Option(help="Run a single curator step.")] = None,
    dry_run: Annotated[bool, typer.Option(help="Preview changes without modifying data.")] = False,
    backend: Annotated[
        str | None,
        typer.Option(
            help="Curator LLM backend: auto | claude | agy | codex | gemini | ollama | none"
        ),
    ] = None,
    export_tasks: Annotated[
        str | None,
        typer.Option(help="Export pending curation tasks JSON to path or '-' for stdout."),
    ] = None,
    apply_tasks: Annotated[
        Path | None,
        typer.Option(help="Apply agent-generated curation JSON from a file."),
    ] = None,
) -> None:
    """Run the curator pipeline or export/apply agent curation tasks."""
    import json

    from scripts_mcp.config import Config
    from scripts_mcp.curator.run import run_curator
    from scripts_mcp.curator.tasks import apply_curation_results, export_curation_tasks
    from scripts_mcp.db import connect, init_schema

    cfg = Config()
    if export_tasks is not None:
        cfg.ensure_dirs()
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
            tasks = export_curation_tasks(conn, cfg)
        finally:
            conn.close()
        rendered = json.dumps(tasks, indent=2, default=str)
        if export_tasks == "-":
            typer.echo(rendered)
        else:
            Path(export_tasks).write_text(rendered, encoding="utf-8")
            typer.echo(f"Exported curation tasks to {export_tasks}")
        return

    if apply_tasks is not None:
        cfg.ensure_dirs()
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
            payload = json.loads(apply_tasks.read_text(encoding="utf-8"))
            res = apply_curation_results(conn, cfg, payload, dry_run=dry_run)
        finally:
            conn.close()
        typer.echo(json.dumps(res, indent=2, default=str))
        return

    res = run_curator(Config(), step=step, dry_run=dry_run, backend=backend)
    typer.echo(json.dumps(res, indent=2, default=str))


@app.command("install-schedule")
def install_schedule_cmd(
    dry_run: Annotated[bool, typer.Option(help="Print schtasks command without running.")] = False,
) -> None:
    """Install the Windows Task Scheduler nightly curator job."""
    from scripts_mcp.curator.schedule import install_schedule

    cmd = install_schedule(dry_run=dry_run)
    typer.echo(" ".join(cmd))


@app.command("uninstall-schedule")
def uninstall_schedule_cmd(
    dry_run: Annotated[bool, typer.Option(help="Print schtasks command without running.")] = False,
) -> None:
    """Uninstall the Windows Task Scheduler nightly curator job."""
    from scripts_mcp.curator.schedule import uninstall_schedule

    cmd = uninstall_schedule(dry_run=dry_run)
    typer.echo(" ".join(cmd))


@app.command()
def ui(
    browser: Annotated[bool, typer.Option(help="Open in default browser instead of pywebview.")] = (
        False
    ),
    no_open: Annotated[bool, typer.Option(help="Run backend without opening a window.")] = False,
    port: Annotated[int, typer.Option(help="Local port (0 = random free port).")] = 0,
) -> None:
    """Launch the local ScriptsMCP desktop app."""
    from app.main import launch_ui

    launch_ui(browser=browser, no_open=no_open, port=port)


@hook_app.command("pre-write")
def hook_pre_write() -> None:
    """PreToolUse Write hook."""
    from scripts_mcp.hooks import run_hook

    raise typer.Exit(code=run_hook("pre-write"))


@hook_app.command("searched")
def hook_searched() -> None:
    """PostToolUse find_script hook."""
    from scripts_mcp.hooks import run_hook

    raise typer.Exit(code=run_hook("searched"))


@hook_app.command("track-file")
def hook_track_file() -> None:
    """PostToolUse Write|Edit hook."""
    from scripts_mcp.hooks import run_hook

    raise typer.Exit(code=run_hook("track-file"))


@hook_app.command("capture")
def hook_capture() -> None:
    """Stop hook to copy candidate scripts to inbox."""
    from scripts_mcp.hooks import run_hook

    raise typer.Exit(code=run_hook("capture"))
