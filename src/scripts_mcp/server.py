"""FastMCP / MCPServer stdio server exposing the 6 script library tools."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from scripts_mcp.config import Config
from scripts_mcp.db import connect, init_schema
from scripts_mcp.ingest import save_script as ingest_save_script
from scripts_mcp.models import Language
from scripts_mcp.search import find_scripts
from scripts_mcp.store import (
    copy_script_to_dir,
    get_script_details,
    report_script_outcome,
)
from scripts_mcp.store import (
    list_collections as store_list_collections,
)


def _compact_json(data: Any) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def create_server(config: Config | None = None) -> MCPServer:
    """Create and configure the 'scripts' MCPServer instance."""
    cfg = config or Config()
    cfg.ensure_dirs()

    mcp = MCPServer("scripts")

    @mcp.tool()
    def find_script(
        task: str,
        language: str | None = None,
        collection: str | None = None,
        top_k: int = 3,
        include_inbox: bool = False,
    ) -> str:
        """Search the library of working scripts BEFORE writing any new script or automation.

        If a hit fits, call copy_script and edit only what differs.
        """
        conn = connect(cfg.db_path)
        try:
            init_schema(conn)
            res = find_scripts(
                conn,
                cfg,
                task,
                language=language,
                collection=collection,
                top_k=top_k,
                include_inbox=include_inbox,
            )
            return _compact_json(res.model_dump())
        finally:
            conn.close()

    @mcp.tool()
    def get_script(
        id: str,
        include_code: bool = False,
        version: int | None = None,
    ) -> str:
        """Fetch full metadata and file path for a script id.

        Set include_code=True only when you need to inspect its source.
        """
        conn = connect(cfg.db_path)
        try:
            init_schema(conn)
            details = get_script_details(
                conn, cfg, id, include_code=include_code, version=version
            )
            return _compact_json(details)
        except KeyError as exc:
            return _compact_json({"error": str(exc)})
        finally:
            conn.close()

    @mcp.tool()
    def copy_script(
        id: str,
        dest_dir: str,
        filename: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """Copy a library script into dest_dir so you can edit and run it without retyping."""
        conn = connect(cfg.db_path)
        try:
            init_schema(conn)
            res = copy_script_to_dir(
                conn, cfg, id, dest_dir, filename=filename, overwrite=overwrite
            )
            return _compact_json(res.model_dump())
        except (KeyError, ValueError, FileExistsError) as exc:
            return _compact_json({"error": str(exc)})
        finally:
            conn.close()

    @mcp.tool()
    def save_script(
        path: str,
        title: str,
        description: str,
        language: Language | None = None,
        collection: str | None = None,
        usage: str | None = None,
        params: list[str] | None = None,
        task: str | None = None,
        based_on: str | None = None,
    ) -> str:
        """Save a new working script (no secrets) into the library inbox for reuse."""
        conn = connect(cfg.db_path)
        try:
            init_schema(conn)
            tags = [task] if task else None
            res = ingest_save_script(
                conn,
                cfg,
                path=path,
                title=title,
                description=description,
                language=language,
                collection=collection,
                usage=usage,
                params=params,
                tags=tags,
                based_on=based_on,
            )
            return _compact_json(res.model_dump())
        finally:
            conn.close()

    @mcp.tool()
    def report(
        id: str,
        worked: bool,
        notes: str | None = None,
        changed_lines: int | None = None,
    ) -> str:
        """Report whether a copied script worked; promotes inbox scripts to trusted."""
        conn = connect(cfg.db_path)
        try:
            init_schema(conn)
            res = report_script_outcome(
                conn, cfg, id, worked=worked, notes=notes, changed_lines=changed_lines
            )
            return _compact_json(res)
        except KeyError as exc:
            return _compact_json({"error": str(exc)})
        finally:
            conn.close()

    @mcp.tool()
    def list_collections() -> str:
        """List available script collections and their active script counts."""
        conn = connect(cfg.db_path)
        try:
            init_schema(conn)
            cols = store_list_collections(conn)
            return _compact_json([c.model_dump() for c in cols])
        finally:
            conn.close()

    return mcp


def run_stdio_server(config: Config | None = None) -> None:
    """Start the MCP server over stdio transport."""
    mcp = create_server(config)
    mcp.run(transport="stdio")
