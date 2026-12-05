"""File-system library store, meta.json mirror, copy, report, and collection queries."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Any

from scripts_mcp.config import Config
from scripts_mcp.db import fetch_script_meta, log_event, resolve_alias, upsert_script
from scripts_mcp.models import (
    CollectionCount,
    CopyResponse,
    FindResponse,
    ScriptMeta,
    TrustState,
    utc_now_iso,
)


def safe_child(base: Path, name: str) -> Path:
    """Resolve `name` as a direct, non-traversal child directory/file of `base`."""
    if not name or name != name.strip() or "\x00" in name:
        raise ValueError(f"Unsafe path component: {name!r}")
    if name.startswith(".") or ".." in name or "/" in name or "\\" in name or ":" in name:
        raise ValueError(f"Unsafe path component: {name!r}")
    if Path(name).is_absolute():
        raise ValueError(f"Unsafe path component: {name!r}")
    base_resolved = base.resolve()
    candidate = (base_resolved / name).resolve()
    if candidate == base_resolved or not candidate.is_relative_to(base_resolved):
        raise ValueError(f"Path escapes base directory: {name!r}")
    return candidate


def script_dir(config: Config, collection: str, slug: str) -> Path:
    """Return the directory for ``<collection>/<slug>`` inside the library."""
    return config.library_dir / collection / slug


def script_home(config: Config, script_id: str) -> Path:
    """Folder holding a script's versions and meta.json.

    Tied to the immutable id (``<collection-at-creation>/<slug>``), never to the current
    ``collection`` label, so regrouping a script does not move or duplicate its files (P4).
    """
    collection, _, slug = script_id.partition("/")
    return script_dir(config, collection, slug)


def _remove_stale_mirror(config: Config, meta: ScriptMeta, home: Path) -> None:
    """Delete a meta.json-only folder left at <collection>/<slug> by older regroup code."""
    stale_dir = script_dir(config, meta.collection, meta.slug)
    if stale_dir == home or not stale_dir.is_dir():
        return
    library = config.library_dir.resolve()
    if not stale_dir.resolve().is_relative_to(library):
        return
    contents = list(stale_dir.iterdir())
    if [p.name for p in contents] != ["meta.json"]:
        return  # real script files live there; never touch them
    try:
        stale = ScriptMeta.model_validate_json(contents[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if stale.id == meta.id:
        contents[0].unlink()
        stale_dir.rmdir()


def write_meta_mirror(config: Config, meta: ScriptMeta) -> Path:
    """Write meta.json alongside the script versions so the library survives DB loss."""
    target_dir = script_home(config, meta.id)
    target_dir.mkdir(parents=True, exist_ok=True)
    meta_path = target_dir / "meta.json"
    meta_path.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
    _remove_stale_mirror(config, meta, target_dir)
    return meta_path


def get_script_details(
    conn: sqlite3.Connection,
    config: Config,
    script_id: str,
    *,
    include_code: bool = False,
    version: int | None = None,
) -> dict[str, Any]:
    """Return full metadata, path, and optionally code (capped at MAX_CODE_LINES)."""
    meta = fetch_script_meta(conn, script_id)
    if meta is None:
        raise KeyError(f"Script not found: {script_id}")

    target_ver = version if version is not None else meta.current_ver
    ver_obj = next((v for v in meta.versions if v.ver == target_ver), None)
    if ver_obj is None:
        raise KeyError(f"Version {target_ver} not found for script {meta.id}")

    log_event(conn, "get", agent=config.agent, script_id=meta.id)
    conn.commit()

    payload = meta.model_dump(exclude={"versions"})
    payload["version"] = ver_obj.ver
    payload["path"] = ver_obj.path
    payload["lines"] = ver_obj.lines

    if include_code:
        text = Path(ver_obj.path).read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        if len(lines) > config.max_code_lines:
            truncated = "\n".join(lines[: config.max_code_lines])
            payload["code"] = (
                f"{truncated}\n# ... truncated at {config.max_code_lines} lines "
                f"(total {len(lines)})"
            )
        else:
            payload["code"] = text

    return payload


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def copy_script_to_dir(
    conn: sqlite3.Connection,
    config: Config,
    script_id: str,
    dest_dir: str | Path,
    *,
    filename: str | None = None,
    overwrite: bool = False,
) -> CopyResponse:
    """Copy the current version of a script into dest_dir without exposing code."""
    dest_root = Path(dest_dir).expanduser().resolve()
    if _is_inside(dest_root, config.data_dir):
        raise ValueError(
            f"Refusing to copy into library directory ({config.data_dir}); choose a project dir."
        )

    meta = fetch_script_meta(conn, script_id)
    if meta is None:
        raise KeyError(f"Script not found: {script_id}")

    ver_obj = next((v for v in meta.versions if v.ver == meta.current_ver), None)
    if ver_obj is None:
        raise KeyError(f"Current version v{meta.current_ver} missing for {meta.id}")

    src_path = Path(ver_obj.path)
    dest_name = Path(filename).name if filename else src_path.name
    dest_root.mkdir(parents=True, exist_ok=True)
    dest_path = dest_root / dest_name

    if dest_path.exists() and not overwrite:
        raise FileExistsError(
            f"Destination already exists: {dest_path}. Pass overwrite=True to replace."
        )

    shutil.copy2(src_path, dest_path)

    meta.uses += 1
    meta.updated_at = utc_now_iso()
    upsert_script(conn, meta)
    write_meta_mirror(config, meta)
    log_event(
        conn,
        "copy",
        agent=config.agent,
        script_id=meta.id,
        payload={"dest": str(dest_path)},
    )
    conn.commit()

    return CopyResponse(
        path=str(dest_path),
        usage=meta.usage,
        deps=[f"{d.name}{d.version or ''}" for d in meta.deps],
    )


def auto_copy_top_hit(
    conn: sqlite3.Connection,
    config: Config,
    res: FindResponse,
    dest_dir: str | Path,
) -> FindResponse:
    """Copy the top hit into dest_dir when it is a confident, unambiguous, trusted match.

    Saves a model round trip (find then copy). Never raises: failures are reported in
    ``copy_error`` and the original hits are left untouched.
    """
    if res.mode != "agent" or not res.hits:
        return res
    top = res.hits[0]
    runner_up = res.hits[1].score if len(res.hits) > 1 else 0.0
    if (
        top.trust != "trusted"
        or top.score < config.auto_copy_min_score
        or top.score - runner_up < config.auto_copy_margin
    ):
        return res
    try:
        copied = copy_script_to_dir(conn, config, top.id, dest_dir)
    except (KeyError, ValueError, FileExistsError, OSError) as exc:
        return res.model_copy(update={"copy_error": str(exc)})
    return res.model_copy(
        update={
            "copied_id": top.id,
            "copied": copied,
            "hint": f"Copied {top.id} to {copied.path}. Edit only what differs; do not retype.",
        }
    )


def report_script_outcome(
    conn: sqlite3.Connection,
    config: Config,
    script_id: str,
    *,
    worked: bool,
    notes: str | None = None,
    changed_lines: int | None = None,
) -> dict[str, Any]:
    """Update trust and success/failure counters for a script."""
    canonical = resolve_alias(conn, script_id)
    meta = fetch_script_meta(conn, canonical)
    if meta is None:
        raise KeyError(f"Script not found: {script_id}")

    now = utc_now_iso()
    if worked:
        meta.successes += 1
        meta.consecutive_failures = 0
        meta.last_success = now
        if meta.trust == "inbox":
            meta.trust = "trusted"
    else:
        meta.failures += 1
        meta.consecutive_failures += 1
        if meta.consecutive_failures >= 3:
            meta.trust = "broken"

    meta.updated_at = now
    upsert_script(conn, meta)
    write_meta_mirror(config, meta)
    log_event(
        conn,
        "report",
        agent=config.agent,
        script_id=meta.id,
        payload={"worked": worked, "notes": notes, "changed_lines": changed_lines},
    )
    conn.commit()
    return {"ok": True, "id": meta.id, "trust": meta.trust}


def set_script_trust(
    conn: sqlite3.Connection, config: Config, script_id: str, trust: TrustState
) -> ScriptMeta:
    """Explicitly update a script's trust state."""
    meta = fetch_script_meta(conn, script_id)
    if meta is None:
        raise KeyError(f"Script not found: {script_id}")
    meta.trust = trust
    meta.updated_at = utc_now_iso()
    upsert_script(conn, meta)
    write_meta_mirror(config, meta)
    conn.commit()
    return meta


def list_collections(conn: sqlite3.Connection) -> list[CollectionCount]:
    """Return script counts per collection (excluding deprecated/broken)."""
    rows = conn.execute(
        """
        SELECT collection, COUNT(*) AS cnt
        FROM scripts
        WHERE trust NOT IN ('deprecated', 'broken')
        GROUP BY collection
        ORDER BY cnt DESC, collection ASC
        """
    ).fetchall()
    return [CollectionCount(collection=str(r["collection"]), count=int(r["cnt"])) for r in rows]
