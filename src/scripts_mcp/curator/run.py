"""Nightly curator orchestrator, backups, health checks, lock file, and proposal actions."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts_mcp.config import Config
from scripts_mcp.curator.describe import ingest_inbox
from scripts_mcp.curator.generalise import (
    find_duplicate_groups,
    generalise_scripts,
    write_smoke_tests,
)
from scripts_mcp.curator.group import ensure_taxonomy, group_uncategorised, save_taxonomy
from scripts_mcp.curator.llm import CuratorLLM, create_curator_llm
from scripts_mcp.db import connect, fetch_script_meta, init_schema, upsert_script
from scripts_mcp.ingest import save_script
from scripts_mcp.models import utc_now_iso
from scripts_mcp.store import safe_child, write_meta_mirror


class CuratorLockError(RuntimeError):
    """Raised when another curator run already holds state/curator.lock."""


def backup_database(config: Config, *, keep: int = 14, dry_run: bool = False) -> Path | None:
    """Step 1: copy index.db to backups/index-YYYYMMDD.db, retaining the newest `keep`."""
    if not config.db_path.is_file():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    dest = config.backups_dir / f"index-{stamp}.db"
    if dry_run:
        return dest

    config.backups_dir.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(config.db_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    existing = sorted(config.backups_dir.glob("index-*.db"))
    for old in existing[:-keep]:
        old.unlink(missing_ok=True)
    return dest


def check_health(
    conn: sqlite3.Connection, config: Config, *, dry_run: bool = False
) -> dict[str, list[str]]:
    """Step 7: flag unresolved Python deps and scripts unused for > 180 days."""
    health: dict[str, list[str]] = {"missing_deps": [], "stale_180d": []}
    rows = conn.execute(
        "SELECT id, language, deps_json, updated_at, last_success FROM scripts "
        "WHERE trust IN ('trusted', 'inbox')"
    ).fetchall()
    now = datetime.now(UTC)

    for row in rows:
        sid = str(row["id"])
        if row["language"] == "python" and row["deps_json"]:
            deps = json.loads(row["deps_json"])
            for dep in deps:
                name = str(dep.get("name", "")).replace("-", "_")
                if name and importlib.util.find_spec(name) is None:
                    health["missing_deps"].append(f"{sid}:{name}")

        ref_ts = str(row["last_success"] or row["updated_at"])
        try:
            dt = datetime.fromisoformat(ref_ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            if (now - dt).total_seconds() / 86400.0 > 180.0:
                health["stale_180d"].append(sid)
        except ValueError:
            pass
    return health


def write_curator_report(
    config: Config, summary: dict[str, Any], *, dry_run: bool = False
) -> Path:
    """Step 8: write logs/curator-YYYYMMDD.md."""
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    report_path = config.logs_dir / f"curator-{stamp}.md"
    if dry_run:
        return report_path
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    lines = [f"# Curator Report ({stamp})", ""]
    for key, val in summary.items():
        lines.append(f"## {key}")
        lines.append(f"```json\n{json.dumps(val, indent=2, default=str)}\n```")
        lines.append("")
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


def run_curator(
    config: Config,
    *,
    step: str | None = None,
    dry_run: bool = False,
    llm: CuratorLLM | None = None,
    backend: str | None = None,
) -> dict[str, Any]:
    """Run all curator steps (or a single named step) under a lock file."""
    config.ensure_dirs()
    lock_file = config.state_dir / "curator.lock"
    if lock_file.exists():
        raise CuratorLockError(f"Curator already running (lock exists: {lock_file}).")

    lock_file.parent.mkdir(parents=True, exist_ok=True)
    if not dry_run:
        lock_file.write_text(utc_now_iso(), encoding="utf-8")

    summary: dict[str, Any] = {"dry_run": dry_run}
    conn = connect(config.db_path)
    try:
        init_schema(conn, embed_model=config.embed_model, embed_dims=config.embed_dims)
        if llm is not None:
            active_llm: CuratorLLM | None = llm
            resolved_backend = "custom"
        else:
            active_llm, resolved_backend = create_curator_llm(config, backend=backend)
        summary["backend"] = resolved_backend

        def _want(name: str) -> bool:
            return step is None or step == name

        if _want("backup"):
            b = backup_database(config, dry_run=dry_run)
            summary["backup"] = str(b) if b else None
        if _want("ingest_inbox"):
            summary["ingest_inbox"] = ingest_inbox(conn, config, active_llm, dry_run=dry_run)
        if _want("group"):
            summary["group"] = group_uncategorised(conn, config, active_llm, dry_run=dry_run)
        if _want("dedupe"):
            summary["dedupe"] = find_duplicate_groups(conn, config, dry_run=dry_run)
        if _want("generalise"):
            summary["generalise"] = generalise_scripts(conn, config, active_llm, dry_run=dry_run)
        if _want("write_tests"):
            summary["write_tests"] = write_smoke_tests(conn, config, dry_run=dry_run)
        if _want("health"):
            summary["health"] = check_health(conn, config, dry_run=dry_run)
        if _want("report"):
            rep = write_curator_report(config, summary, dry_run=dry_run)
            summary["report_path"] = str(rep)
        return summary
    finally:
        conn.close()
        if not dry_run:
            lock_file.unlink(missing_ok=True)


def list_proposals(config: Config) -> list[dict[str, Any]]:
    """List pending curator proposals under proposals/*/proposal.json."""
    if not config.proposals_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for prop_dir in sorted(config.proposals_dir.iterdir()):
        pfile = prop_dir / "proposal.json"
        if not pfile.is_file():
            continue
        data = json.loads(pfile.read_text(encoding="utf-8"))
        diff_file = prop_dir / "patch.diff"
        if diff_file.is_file():
            data["diff"] = diff_file.read_text(encoding="utf-8")
        out.append(data)
    return out


def accept_proposal(
    conn: sqlite3.Connection, config: Config, proposal_id: str
) -> dict[str, Any]:
    """Apply a pending proposal and remove it from proposals/."""
    prop_dir = safe_child(config.proposals_dir, proposal_id)
    pfile = prop_dir / "proposal.json"
    if not pfile.is_file():
        raise KeyError(f"Proposal not found: {proposal_id}")
    data = json.loads(pfile.read_text(encoding="utf-8"))
    kind = data.get("kind")

    if kind == "merge":
        keep_id = str(data["keep_id"])
        for rem_id in data.get("remove_ids", []):
            meta = fetch_script_meta(conn, str(rem_id))
            if meta is not None:
                meta.trust = "deprecated"
                meta.updated_at = utc_now_iso()
                upsert_script(conn, meta)
                write_meta_mirror(config, meta)
            conn.execute(
                "INSERT OR REPLACE INTO aliases(old_id, new_id) VALUES (?, ?)",
                (str(rem_id), keep_id),
            )
        conn.commit()
    elif kind == "generalise":
        sid = str(data["script_id"])
        cand_path = Path(str(data["candidate_path"]))
        meta = fetch_script_meta(conn, sid)
        if meta is not None and cand_path.is_file():
            save_script(
                conn,
                config,
                path=cand_path,
                title=meta.title,
                description=meta.description,
                based_on=meta.id,
                source="curator",
                promote=True,  # owner accepted this proposal: make it current
            )
    elif kind == "new_collection":
        col_name = str(data["collection_name"])
        tax = ensure_taxonomy(config)
        if col_name not in tax:
            tax.append(col_name)
            save_taxonomy(config, tax)

    shutil.rmtree(prop_dir, ignore_errors=True)
    return {"ok": True, "accepted": proposal_id, "kind": kind}


def reject_proposal(config: Config, proposal_id: str) -> dict[str, Any]:
    """Delete a pending proposal without applying it."""
    prop_dir = safe_child(config.proposals_dir, proposal_id)
    if not prop_dir.is_dir():
        raise KeyError(f"Proposal not found: {proposal_id}")
    shutil.rmtree(prop_dir, ignore_errors=True)
    return {"ok": True, "rejected": proposal_id}
