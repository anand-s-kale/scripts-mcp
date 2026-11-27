"""Graphify-style agent-driven curation: export pending tasks & apply agent results."""

from __future__ import annotations

import difflib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from scripts_mcp.config import Config
from scripts_mcp.curator.describe import DescribeResult, _find_script_in_dir
from scripts_mcp.curator.generalise import GeneraliseResult
from scripts_mcp.curator.group import GroupDecision, ensure_taxonomy
from scripts_mcp.db import fetch_script_meta, upsert_script
from scripts_mcp.ingest import save_script
from scripts_mcp.models import slugify, utc_now_iso
from scripts_mcp.secrets import scan_secrets
from scripts_mcp.store import safe_child, write_meta_mirror


def _is_safe_script_id(sid: str) -> bool:
    if not sid or sid != sid.strip() or "\x00" in sid:
        return False
    if ".." in sid or "\\" in sid or ":" in sid or sid.startswith(".") or sid.startswith("/"):
        return False
    return True


def _is_safe_proposal_name(name: str) -> bool:
    if not name or name != name.strip() or "\x00" in name:
        return False
    if (
        name.startswith(".")
        or ".." in name
        or "/" in name
        or "\\" in name
        or ":" in name
        or Path(name).is_absolute()
    ):
        return False
    return True


def export_curation_tasks(
    conn: sqlite3.Connection,
    config: Config,
    *,
    max_items: int = 10,
) -> dict[str, Any]:
    """Export compact pending inbox, uncategorised, and unreviewed generalise paths."""
    taxonomy = ensure_taxonomy(config)
    inbox_items: list[dict[str, Any]] = []
    rejected_inbox: list[str] = []

    if config.inbox_dir.is_dir():
        for item_dir in sorted(config.inbox_dir.iterdir()):
            if len(inbox_items) >= max_items:
                break
            if not item_dir.is_dir() or item_dir.name.startswith("_"):
                continue
            script_file = _find_script_in_dir(item_dir)
            if script_file is None:
                continue
            content = script_file.read_text(encoding="utf-8", errors="replace")
            if scan_secrets(content):
                rejected_inbox.append(item_dir.name)
                rej_dir = config.inbox_dir / "_rejected"
                rej_dir.mkdir(parents=True, exist_ok=True)
                dest = safe_child(rej_dir, item_dir.name)
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.move(str(item_dir), str(dest))
                continue

            capture_path = item_dir / "capture.json"
            capture: dict[str, Any] = {}
            if capture_path.is_file():
                capture = json.loads(capture_path.read_text(encoding="utf-8"))
            inbox_items.append(
                {
                    "item_id": item_dir.name,
                    "filename": script_file.name,
                    "path": str(script_file),
                    "lines": len(content.splitlines()),
                    "capture": capture,
                }
            )

    uncat_rows = conn.execute(
        "SELECT id, title, description, tags_json FROM scripts "
        "WHERE collection = 'uncategorised' ORDER BY updated_at DESC LIMIT ?",
        (max_items,),
    ).fetchall()
    uncategorised = [
        {
            "script_id": str(r["id"]),
            "title": str(r["title"]),
            "description": str(r["description"]),
            "tags": json.loads(r["tags_json"]) if r["tags_json"] else [],
        }
        for r in uncat_rows
    ]

    gen_rows = conn.execute(
        "SELECT id FROM scripts "
        "WHERE trust = 'trusted' AND COALESCE(generalise_reviewed_ver, 0) < current_ver "
        "ORDER BY uses DESC, updated_at DESC LIMIT ?",
        (max_items,),
    ).fetchall()
    generalise_items: list[dict[str, Any]] = []
    for row in gen_rows:
        meta = fetch_script_meta(conn, str(row["id"]))
        if meta is None:
            continue
        ver_obj = next((v for v in meta.versions if v.ver == meta.current_ver), None)
        if ver_obj is None or not Path(ver_obj.path).is_file():
            continue
        generalise_items.append(
            {
                "script_id": meta.id,
                "language": meta.language,
                "title": meta.title,
                "current_ver": meta.current_ver,
                "path": ver_obj.path,
                "lines": ver_obj.lines,
            }
        )

    return {
        "taxonomy": taxonomy,
        "inbox": inbox_items,
        "uncategorised": uncategorised,
        "generalise": generalise_items,
        "rejected_inbox": rejected_inbox,
        "expected_schema": {
            "inbox": {
                "<item_id>": {
                    "title": "str",
                    "description": "str <= 300 chars",
                    "usage": "str | null",
                    "params": ["str"],
                    "tags": ["str"],
                    "collection": "one from taxonomy",
                    "synthetic_queries": ["3-5 search phrasings"],
                    "entities": ["libraries/APIs"],
                }
            },
            "group": {
                "<script_id>": {
                    "collection": "one from taxonomy",
                    "new_collection_proposal": "str | null",
                }
            },
            "generalise": {
                "<script_id>": {
                    "changed": "bool",
                    "code": "full updated script",
                    "summary": "one-line summary",
                }
            },
        },
    }


def apply_curation_results(
    conn: sqlite3.Connection,
    config: Config,
    results: dict[str, Any],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate and apply agent-produced curation JSON (proposals only, never auto-executes)."""
    taxonomy = ensure_taxonomy(config)
    summary: dict[str, Any] = {
        "dry_run": dry_run,
        "ingested": [],
        "grouped": [],
        "proposed_collections": [],
        "generalise": {"auto_accepted": [], "proposed": []},
        "errors": [],
    }

    inbox_map = results.get("inbox") or {}
    if isinstance(inbox_map, dict):
        for item_id, raw_desc in inbox_map.items():
            try:
                item_dir = safe_child(config.inbox_dir, str(item_id))
            except ValueError:
                summary["errors"].append(f"inbox:{item_id}:unsafe_path")
                continue
            script_file = _find_script_in_dir(item_dir) if item_dir.is_dir() else None
            if script_file is None:
                summary["errors"].append(f"inbox:{item_id}:not_found")
                continue
            try:
                desc = DescribeResult.model_validate(raw_desc)
            except ValidationError as exc:
                summary["errors"].append(f"inbox:{item_id}:{exc.error_count()}_validation_errors")
                continue

            chosen_col = desc.collection if desc.collection in taxonomy else "uncategorised"
            if dry_run:
                summary["ingested"].append(f"dry-run:{chosen_col}/{item_id}")
                continue

            res = save_script(
                conn,
                config,
                path=script_file,
                title=desc.title,
                description=desc.description[:300],
                collection=chosen_col,
                usage=desc.usage,
                params=desc.params,
                tags=desc.tags,
                source="agent-curator",
                synthetic_queries=desc.synthetic_queries,
                entities=desc.entities,
            )
            if res.id and res.status == "inbox":
                summary["ingested"].append(res.id)
                shutil.rmtree(item_dir, ignore_errors=True)
            elif res.status == "duplicate":
                shutil.rmtree(item_dir, ignore_errors=True)
            else:
                summary["errors"].append(f"inbox:{item_id}:{res.reason}")

    group_map = results.get("group") or {}
    if isinstance(group_map, dict):
        for sid, raw_grp in group_map.items():
            sid_str = str(sid)
            if not _is_safe_script_id(sid_str):
                summary["errors"].append(f"group:{sid}:unsafe_id")
                continue
            try:
                decision = GroupDecision.model_validate(raw_grp)
            except ValidationError as exc:
                summary["errors"].append(f"group:{sid}: {exc.error_count()}_validation_errors")
                continue
            if (
                decision.new_collection_proposal
                and decision.new_collection_proposal not in taxonomy
            ):
                raw_prop = decision.new_collection_proposal
                if not _is_safe_proposal_name(raw_prop):
                    summary["errors"].append(f"group:{sid}:unsafe_collection_proposal")
                    continue
                col_slug = slugify(raw_prop)
                try:
                    prop_dir = safe_child(config.proposals_dir, f"new-col-{col_slug}")
                except ValueError:
                    summary["errors"].append(f"group:{sid}:unsafe_collection_proposal")
                    continue
                summary["proposed_collections"].append(col_slug)
                if not dry_run:
                    prop_dir.mkdir(parents=True, exist_ok=True)
                    (prop_dir / "proposal.json").write_text(
                        json.dumps(
                            {
                                "id": prop_dir.name,
                                "kind": "new_collection",
                                "script_id": sid_str,
                                "collection_name": col_slug,
                                "created_at": utc_now_iso(),
                            },
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
            if decision.collection in taxonomy and decision.collection != "uncategorised":
                summary["grouped"].append(f"{sid_str} -> {decision.collection}")
                if not dry_run:
                    meta = fetch_script_meta(conn, sid_str)
                    if meta is not None:
                        meta.collection = decision.collection
                        meta.updated_at = utc_now_iso()
                        upsert_script(conn, meta)
                        write_meta_mirror(config, meta)
        if not dry_run:
            conn.commit()

    gen_map = results.get("generalise") or {}
    if isinstance(gen_map, dict):
        for sid, raw_gen in gen_map.items():
            sid_str = str(sid)
            if not _is_safe_script_id(sid_str):
                summary["errors"].append(f"generalise:{sid}:unsafe_id")
                continue
            try:
                gen = GeneraliseResult.model_validate(raw_gen)
            except ValidationError as exc:
                summary["errors"].append(f"generalise:{sid}:{exc.error_count()}_validation_errors")
                continue
            meta = fetch_script_meta(conn, sid_str)
            if meta is None:
                summary["errors"].append(f"generalise:{sid}:not_found")
                continue

            if not dry_run:
                meta.generalise_reviewed_ver = meta.current_ver
                upsert_script(conn, meta)
                write_meta_mirror(config, meta)
                conn.commit()

            if not gen.changed or not gen.code.strip():
                continue
            ver_obj = next((v for v in meta.versions if v.ver == meta.current_ver), None)
            if ver_obj is None or not Path(ver_obj.path).is_file():
                continue

            orig_code = Path(ver_obj.path).read_text(encoding="utf-8", errors="replace")
            diff_text = "".join(
                difflib.unified_diff(
                    orig_code.splitlines(keepends=True),
                    gen.code.splitlines(keepends=True),
                    fromfile=f"{meta.id}@v{meta.current_ver}",
                    tofile=f"{meta.id}@v{meta.current_ver + 1}",
                )
            )
            if not diff_text:
                continue

            # Never execute or auto-accept caller-supplied code over MCP/--apply-tasks;
            # always write a proposal for explicit owner review.
            prop_id = f"gen-{slugify(meta.id)}"
            try:
                prop_dir = safe_child(config.proposals_dir, prop_id)
            except ValueError:
                summary["errors"].append(f"generalise:{sid}:unsafe_proposal_id")
                continue

            summary["generalise"]["proposed"].append(meta.id)
            if not dry_run:
                prop_dir.mkdir(parents=True, exist_ok=True)
                cand_path = prop_dir / f"candidate{Path(ver_obj.path).suffix}"
                cand_path.write_text(gen.code, encoding="utf-8")
                (prop_dir / "patch.diff").write_text(diff_text, encoding="utf-8")
                (prop_dir / "proposal.json").write_text(
                    json.dumps(
                        {
                            "id": prop_id,
                            "kind": "generalise",
                            "script_id": meta.id,
                            "summary": gen.summary,
                            "validation_note": (
                                "Pending owner review (MCP/apply-tasks never auto-executes "
                                "or auto-accepts)."
                            ),
                            "candidate_path": str(cand_path),
                            "created_at": utc_now_iso(),
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )

    return summary
