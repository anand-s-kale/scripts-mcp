"""FastAPI backend for the ScriptsMCP local desktop app."""

from __future__ import annotations

import difflib
import json
import os
import secrets
import shutil
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from scripts_mcp.config import Config
from scripts_mcp.curator.group import ensure_taxonomy, save_taxonomy
from scripts_mcp.curator.run import accept_proposal, list_proposals, reject_proposal
from scripts_mcp.db import connect, fetch_script_meta, init_schema, row_to_script_meta
from scripts_mcp.ingest import promote_pending_version, reject_pending_version, save_script
from scripts_mcp.models import SCRIPT_EXTENSIONS, TrustState
from scripts_mcp.search import find_scripts
from scripts_mcp.store import list_collections, safe_child, set_script_trust

STATIC_DIR = Path(__file__).resolve().parent / "static"


class StatusUpdateBody(BaseModel):
    trust: TrustState


class InboxApproveBody(BaseModel):
    title: str
    description: str
    collection: str = "uncategorised"
    usage: str | None = None
    tags: list[str] = []


class TaxonomyBody(BaseModel):
    collections: list[str]


DEFAULT_ALLOWED_HOSTS: tuple[str, ...] = ("127.0.0.1", "localhost")


def create_app(
    config: Config | None = None,
    token: str | None = None,
    *,
    allowed_hosts: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_HOSTS,
) -> FastAPI:
    """Build the FastAPI application bound to the given Config and launch token.

    Requests whose Host header is not in ``allowed_hosts`` are rejected (blocks DNS
    rebinding). The token is never embedded in served HTML: the launcher passes it in
    the URL fragment (``#token=...``), which browsers never send to the server.
    """
    cfg = config or Config()
    cfg.ensure_dirs()
    launch_token = token or secrets.token_urlsafe(32)

    app = FastAPI(title="ScriptsMCP Desktop", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))

    def _require_token(
        x_scripts_token: str | None = Header(default=None, alias="X-Scripts-Token"),
    ) -> None:
        if not x_scripts_token or not secrets.compare_digest(x_scripts_token, launch_token):
            raise HTTPException(status_code=401, detail="Invalid or missing token")

    def _open_db() -> Any:
        conn = connect(cfg.db_path)
        init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
        return conn

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/api/collections", dependencies=[Depends(_require_token)])
    def api_collections() -> list[dict[str, Any]]:
        conn = _open_db()
        try:
            return [c.model_dump() for c in list_collections(conn)]
        finally:
            conn.close()

    @app.get("/api/scripts", dependencies=[Depends(_require_token)])
    def api_scripts(
        q: str = Query(default=""),
        collection: str | None = Query(default=None),
        language: str | None = Query(default=None),
        trust: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        conn = _open_db()
        try:
            if q.strip():
                res = find_scripts(
                    conn,
                    cfg,
                    q,
                    language=language,
                    collection=collection,
                    top_k=25,
                    include_inbox=(trust in (None, "inbox")),
                    log=False,
                )
                hits = [h.model_dump() for h in res.hits]
                if trust:
                    hits = [h for h in hits if h["trust"] == trust]
                return hits

            clauses: list[str] = []
            params: list[object] = []
            if collection:
                clauses.append("s.collection = ?")
                params.append(collection)
            if language:
                clauses.append("s.language = ?")
                params.append(language)
            if trust:
                clauses.append("s.trust = ?")
                params.append(trust)

            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""
                SELECT s.*, COALESCE(v.lines, 0) AS lines
                FROM scripts s
                LEFT JOIN versions v ON v.script_id = s.id AND v.ver = s.current_ver
                {where}
                ORDER BY s.updated_at DESC
                """,
                params,
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                meta = row_to_script_meta(r)
                total = meta.successes + meta.failures
                out.append(
                    {
                        "id": meta.id,
                        "title": meta.title,
                        "language": meta.language,
                        "collection": meta.collection,
                        "description": meta.description,
                        "usage": meta.usage,
                        "trust": meta.trust,
                        "success_rate": round(meta.successes / total, 2) if total else 0.0,
                        "uses": meta.uses,
                        "lines": int(r["lines"]),
                        "updated_at": meta.updated_at,
                    }
                )
            return out
        finally:
            conn.close()

    @app.get("/api/scripts/{collection}/{slug}", dependencies=[Depends(_require_token)])
    def api_script_detail(
        collection: str,
        slug: str,
        version: int | None = Query(default=None),
        diff_from: int | None = Query(default=None),
        diff_to: int | None = Query(default=None),
    ) -> dict[str, Any]:
        conn = _open_db()
        try:
            sid = f"{collection}/{slug}"
            meta = fetch_script_meta(conn, sid)
            if meta is None:
                raise HTTPException(status_code=404, detail=f"Script not found: {sid}")
            target_ver = version or meta.current_ver
            ver_obj = next((v for v in meta.versions if v.ver == target_ver), None)
            code = ""
            if ver_obj is not None and Path(ver_obj.path).is_file():
                code = Path(ver_obj.path).read_text(encoding="utf-8", errors="replace")

            diff_text = ""
            if diff_from is not None and diff_to is not None:
                v_a = next((v for v in meta.versions if v.ver == diff_from), None)
                v_b = next((v for v in meta.versions if v.ver == diff_to), None)
                if v_a and v_b and Path(v_a.path).is_file() and Path(v_b.path).is_file():
                    a_lines = Path(v_a.path).read_text(encoding="utf-8").splitlines(keepends=True)
                    b_lines = Path(v_b.path).read_text(encoding="utf-8").splitlines(keepends=True)
                    diff_text = "".join(
                        difflib.unified_diff(
                            a_lines, b_lines, fromfile=f"v{diff_from}", tofile=f"v{diff_to}"
                        )
                    )

            ev_rows = conn.execute(
                "SELECT id, ts, agent, kind, query, payload_json "
                "FROM events WHERE script_id = ? ORDER BY id DESC LIMIT 30",
                (meta.id,),
            ).fetchall()
            events = [dict(r) for r in ev_rows]

            pending_diff = ""
            if meta.pending is not None:
                cur = next((v for v in meta.versions if v.ver == meta.current_ver), None)
                pend = next((v for v in meta.versions if v.ver == meta.pending.ver), None)
                if cur and pend and Path(cur.path).is_file() and Path(pend.path).is_file():
                    pending_diff = "".join(
                        difflib.unified_diff(
                            Path(cur.path).read_text(encoding="utf-8").splitlines(keepends=True),
                            Path(pend.path).read_text(encoding="utf-8").splitlines(keepends=True),
                            fromfile=f"v{cur.ver} (current)",
                            tofile=f"v{pend.ver} (pending)",
                        )
                    )
            return {
                "meta": meta.model_dump(),
                "code": code,
                "active_version": target_ver,
                "diff": diff_text,
                "pending_diff": pending_diff,
                "events": events,
            }
        finally:
            conn.close()

    @app.post(
        "/api/scripts/{collection}/{slug}/pending/{action}",
        dependencies=[Depends(_require_token)],
    )
    def api_pending_version(collection: str, slug: str, action: str) -> dict[str, Any]:
        if action not in ("approve", "reject"):
            raise HTTPException(status_code=400, detail="action must be approve or reject")
        conn = _open_db()
        try:
            sid = f"{collection}/{slug}"
            if action == "approve":
                meta = promote_pending_version(conn, cfg, sid)
            else:
                meta = reject_pending_version(conn, cfg, sid)
            return {"ok": True, "id": meta.id, "current_ver": meta.current_ver}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        finally:
            conn.close()

    @app.post("/api/scripts/{collection}/{slug}/status", dependencies=[Depends(_require_token)])
    def api_update_status(
        collection: str, slug: str, body: StatusUpdateBody
    ) -> dict[str, Any]:
        conn = _open_db()
        try:
            meta = set_script_trust(conn, cfg, f"{collection}/{slug}", body.trust)
            return {"ok": True, "id": meta.id, "trust": meta.trust}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        finally:
            conn.close()

    @app.post(
        "/api/scripts/{collection}/{slug}/open-folder", dependencies=[Depends(_require_token)]
    )
    def api_open_folder(collection: str, slug: str) -> dict[str, Any]:
        try:
            col_dir = safe_child(cfg.library_dir, collection)
            folder = safe_child(col_dir, slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not folder.is_dir():
            raise HTTPException(status_code=404, detail="Folder not found")
        if hasattr(os, "startfile"):
            os.startfile(str(folder))  # noqa: S606
        return {"ok": True, "path": str(folder)}

    @app.get("/api/inbox", dependencies=[Depends(_require_token)])
    def api_inbox() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if not cfg.inbox_dir.is_dir():
            return items
        for d in sorted(cfg.inbox_dir.iterdir()):
            if not d.is_dir() or d.name.startswith("_"):
                continue
            script_file = next(
                (
                    p
                    for p in sorted(d.iterdir())
                    if p.is_file() and p.suffix.lower() in SCRIPT_EXTENSIONS
                ),
                None,
            )
            if script_file is None:
                continue
            cap_file = d / "capture.json"
            capture = (
                json.loads(cap_file.read_text(encoding="utf-8")) if cap_file.is_file() else {}
            )
            items.append(
                {
                    "id": d.name,
                    "filename": script_file.name,
                    "code": script_file.read_text(encoding="utf-8", errors="replace"),
                    "capture": capture,
                }
            )
        return items

    @app.post("/api/inbox/{item_id}/approve", dependencies=[Depends(_require_token)])
    def api_inbox_approve(item_id: str, body: InboxApproveBody) -> dict[str, Any]:
        try:
            item_dir = safe_child(cfg.inbox_dir, item_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item_dir.is_dir():
            raise HTTPException(status_code=404, detail="Inbox item not found")
        script_file = next(
            (
                p
                for p in sorted(item_dir.iterdir())
                if p.is_file() and p.suffix.lower() in SCRIPT_EXTENSIONS
            ),
            None,
        )
        if script_file is None:
            raise HTTPException(status_code=404, detail="Script file missing")
        conn = _open_db()
        try:
            res = save_script(
                conn,
                cfg,
                path=script_file,
                title=body.title,
                description=body.description,
                collection=body.collection,
                usage=body.usage,
                tags=body.tags,
                trust="trusted",
                source="desktop-ui",
            )
            if res.status == "rejected":
                raise HTTPException(status_code=400, detail=res.reason)
            shutil.rmtree(item_dir, ignore_errors=True)
            return res.model_dump()
        finally:
            conn.close()

    @app.post("/api/inbox/{item_id}/reject", dependencies=[Depends(_require_token)])
    def api_inbox_reject(item_id: str) -> dict[str, Any]:
        try:
            item_dir = safe_child(cfg.inbox_dir, item_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item_dir.is_dir():
            raise HTTPException(status_code=404, detail="Inbox item not found")
        shutil.rmtree(item_dir, ignore_errors=True)
        return {"ok": True, "rejected": item_id}

    @app.get("/api/proposals", dependencies=[Depends(_require_token)])
    def api_proposals() -> list[dict[str, Any]]:
        return list_proposals(cfg)

    @app.post("/api/proposals/{proposal_id}/accept", dependencies=[Depends(_require_token)])
    def api_proposal_accept(proposal_id: str) -> dict[str, Any]:
        conn = _open_db()
        try:
            return accept_proposal(conn, cfg, proposal_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        finally:
            conn.close()

    @app.post("/api/proposals/{proposal_id}/reject", dependencies=[Depends(_require_token)])
    def api_proposal_reject(proposal_id: str) -> dict[str, Any]:
        try:
            return reject_proposal(cfg, proposal_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/stats", dependencies=[Depends(_require_token)])
    def api_stats() -> dict[str, Any]:
        conn = _open_db()
        try:
            total_scripts = int(
                conn.execute("SELECT COUNT(*) FROM scripts").fetchone()[0]
            )
            trusted_scripts = int(
                conn.execute("SELECT COUNT(*) FROM scripts WHERE trust = 'trusted'").fetchone()[0]
            )
            searches = int(
                conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'find'").fetchone()[0]
            )
            copies = int(
                conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'copy'").fetchone()[0]
            )
            find_rows = conn.execute(
                "SELECT substr(ts, 1, 10) AS day, payload_json FROM events WHERE kind = 'find'"
            ).fetchall()
            non_empty_finds = 0
            per_day: dict[str, int] = {}
            for r in find_rows:
                day = str(r["day"])
                per_day[day] = per_day.get(day, 0) + 1
                if r["payload_json"]:
                    pl = json.loads(r["payload_json"])
                    if pl.get("hits"):
                        non_empty_finds += 1

            agent_rows = conn.execute(
                "SELECT COALESCE(agent, 'unknown') AS agent, COUNT(*) AS cnt "
                "FROM events GROUP BY agent ORDER BY cnt DESC"
            ).fetchall()
            top_rows = conn.execute(
                "SELECT id, title, uses, successes, failures FROM scripts "
                "ORDER BY uses DESC LIMIT 8"
            ).fetchall()
            return {
                "total_scripts": total_scripts,
                "trusted_scripts": trusted_scripts,
                "searches": searches,
                "hit_rate": round(non_empty_finds / searches, 2) if searches else 0.0,
                "copies": copies,
                "estimated_output_tokens_saved": copies * 1350,
                "searches_per_day": [{"day": d, "count": c} for d, c in sorted(per_day.items())],
                "agents": [dict(r) for r in agent_rows],
                "top_scripts": [dict(r) for r in top_rows],
            }
        finally:
            conn.close()

    @app.get("/api/settings", dependencies=[Depends(_require_token)])
    def api_settings() -> dict[str, Any]:
        return {
            "data_dir": str(cfg.data_dir),
            "search_mode": cfg.search_mode,
            "curator_backend": cfg.curator_backend,
            "agent_min_score": cfg.agent_min_score,
            "embed_model": cfg.embed_model,
            "embed_dims": cfg.embed_dims,
            "rerank_model": cfg.rerank_model,
            "min_score": cfg.min_score,
            "ollama_model": cfg.ollama_model,
            "ollama_host": cfg.ollama_host,
        }

    @app.get("/api/taxonomy", dependencies=[Depends(_require_token)])
    def api_get_taxonomy() -> dict[str, list[str]]:
        return {"collections": ensure_taxonomy(cfg)}

    @app.put("/api/taxonomy", dependencies=[Depends(_require_token)])
    def api_put_taxonomy(body: TaxonomyBody) -> dict[str, list[str]]:
        return {"collections": save_taxonomy(cfg, body.collections)}

    return app
