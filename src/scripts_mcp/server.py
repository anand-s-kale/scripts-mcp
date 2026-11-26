"""MCPServer stdio server exposing the 6 script library tools (async offloaded)."""

from __future__ import annotations

import asyncio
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

    # Check embedding model compatibility on startup
    boot_conn = connect(cfg.db_path)
    try:
        init_schema(
            boot_conn,
            embed_model=cfg.embed_model,
            embed_dims=cfg.embed_dims,
            check_model=True,
        )
    finally:
        boot_conn.close()

    mcp = MCPServer("scripts")

    def _find_sync(
        task: str,
        language: str | None,
        collection: str | None,
        top_k: int,
        include_inbox: bool,
    ) -> str:
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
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
    async def find_script(
        task: str,
        language: str | None = None,
        collection: str | None = None,
        top_k: int = 3,
        include_inbox: bool = False,
    ) -> str:
        """Search the library of working scripts BEFORE writing any new script or automation.

        If a hit fits, call copy_script and edit only what differs.
        """
        return await asyncio.to_thread(
            _find_sync, task, language, collection, top_k, include_inbox
        )

    def _get_sync(id: str, include_code: bool, version: int | None) -> str:
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
            details = get_script_details(
                conn, cfg, id, include_code=include_code, version=version
            )
            return _compact_json(details)
        except KeyError as exc:
            return _compact_json({"error": str(exc)})
        finally:
            conn.close()

    @mcp.tool()
    async def get_script(
        id: str,
        include_code: bool = False,
        version: int | None = None,
    ) -> str:
        """Fetch full metadata and file path for a script id.

        Set include_code=True only when you need to inspect its source.
        """
        return await asyncio.to_thread(_get_sync, id, include_code, version)

    def _copy_sync(
        id: str, dest_dir: str, filename: str | None, overwrite: bool
    ) -> str:
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
            res = copy_script_to_dir(
                conn, cfg, id, dest_dir, filename=filename, overwrite=overwrite
            )
            return _compact_json(res.model_dump())
        except (KeyError, ValueError, FileExistsError) as exc:
            return _compact_json({"error": str(exc)})
        finally:
            conn.close()

    @mcp.tool()
    async def copy_script(
        id: str,
        dest_dir: str,
        filename: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """Copy a library script into dest_dir so you can edit and run it without retyping."""
        return await asyncio.to_thread(_copy_sync, id, dest_dir, filename, overwrite)

    def _save_sync(
        path: str,
        title: str,
        description: str,
        language: Language | None,
        collection: str | None,
        usage: str | None,
        params: list[str] | None,
        task: str | None,
        based_on: str | None,
    ) -> str:
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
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
    async def save_script(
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
        return await asyncio.to_thread(
            _save_sync,
            path,
            title,
            description,
            language,
            collection,
            usage,
            params,
            task,
            based_on,
        )

    def _report_sync(
        id: str, worked: bool, notes: str | None, changed_lines: int | None
    ) -> str:
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
            res = report_script_outcome(
                conn, cfg, id, worked=worked, notes=notes, changed_lines=changed_lines
            )
            return _compact_json(res)
        except KeyError as exc:
            return _compact_json({"error": str(exc)})
        finally:
            conn.close()

    @mcp.tool()
    async def report(
        id: str,
        worked: bool,
        notes: str | None = None,
        changed_lines: int | None = None,
    ) -> str:
        """Report whether a copied script worked; promotes inbox scripts to trusted."""
        return await asyncio.to_thread(_report_sync, id, worked, notes, changed_lines)

    def _list_collections_sync() -> str:
        conn = connect(cfg.db_path)
        try:
            init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
            cols = store_list_collections(conn)
            return _compact_json([c.model_dump() for c in cols])
        finally:
            conn.close()

    @mcp.tool()
    async def list_collections() -> str:
        """List available script collections and their active script counts."""
        return await asyncio.to_thread(_list_collections_sync)

    return mcp


def run_stdio_server(config: Config | None = None) -> None:
    """Start the MCP server over stdio transport."""
    mcp = create_server(config)
    mcp.run(transport="stdio")
