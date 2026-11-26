"""Import-light Claude Code hook handlers (< 300 ms, fail-open)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from scripts_mcp.config import Config
from scripts_mcp.models import SCRIPT_EXTENSIONS, utc_now_iso


def _hooks_disabled() -> bool:
    return os.environ.get("SCRIPTS_MCP_HOOKS", "").lower() in ("off", "0", "false")


def _read_stdin_json() -> dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def _session_path(config: Config, session_id: str) -> Path:
    safe_id = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in session_id) or "default"
    return config.sessions_dir / f"{safe_id}.json"


def _load_session(path: Path) -> dict[str, Any]:
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {"searched": False, "candidates": {}}


def _save_session(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def handle_pre_write(payload: dict[str, Any], config: Config) -> str | None:
    """Deny creating a new script file until find_script was called in the session."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    file_path_str = tool_input.get("file_path")
    if not isinstance(file_path_str, str) or not file_path_str:
        return None

    target = Path(file_path_str)
    if target.suffix.lower() not in SCRIPT_EXTENSIONS:
        return None
    if target.exists():
        return None

    session_id = str(payload.get("session_id") or "default")
    state = _load_session(_session_path(config, session_id))
    if state.get("searched") is True:
        return None

    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    "Call find_script first: a working script for this may already exist. "
                    "If nothing fits, writing a new file is allowed afterwards."
                ),
            }
        },
        separators=(",", ":"),
    )


def handle_searched(payload: dict[str, Any], config: Config) -> None:
    """Mark session as having called find_script."""
    session_id = str(payload.get("session_id") or "default")
    sess_file = _session_path(config, session_id)
    state = _load_session(sess_file)
    state["searched"] = True
    _save_session(sess_file, state)


def handle_track_file(payload: dict[str, Any], config: Config) -> None:
    """Record a written/edited script file outside the library as a capture candidate."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return
    file_path_str = tool_input.get("file_path")
    if not isinstance(file_path_str, str) or not file_path_str:
        return

    target = Path(file_path_str)
    if target.suffix.lower() not in SCRIPT_EXTENSIONS or not target.is_file():
        return
    if _is_inside(target, config.data_dir):
        return

    session_id = str(payload.get("session_id") or "default")
    sess_file = _session_path(config, session_id)
    state = _load_session(sess_file)
    candidates = state.setdefault("candidates", {})
    if isinstance(candidates, dict):
        candidates[str(target.resolve())] = {
            "sha256": _sha256_file(target),
            "cwd": payload.get("cwd"),
            "captured_sha": (
                candidates.get(str(target.resolve()), {}).get("captured_sha")
                if isinstance(candidates.get(str(target.resolve())), dict)
                else None
            ),
        }
    _save_session(sess_file, state)


def handle_capture(payload: dict[str, Any], config: Config) -> None:
    """Copy uncaptured candidate scripts into inbox/<sha12>/ with capture.json."""
    session_id = str(payload.get("session_id") or "default")
    sess_file = _session_path(config, session_id)
    state = _load_session(sess_file)
    candidates = state.get("candidates")
    if not isinstance(candidates, dict):
        return

    changed = False
    for path_str, info in candidates.items():
        if not isinstance(info, dict):
            continue
        target = Path(path_str)
        if not target.is_file():
            continue
        current_sha = _sha256_file(target)
        if info.get("captured_sha") == current_sha:
            continue

        sha12 = current_sha[:12]
        inbox_item_dir = config.inbox_dir / sha12
        inbox_item_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, inbox_item_dir / f"script{target.suffix.lower()}")
        capture_meta = {
            "session_id": session_id,
            "cwd": info.get("cwd") or payload.get("cwd"),
            "original_path": path_str,
            "sha256": current_sha,
            "agent": "claude-code",
            "captured_at": utc_now_iso(),
        }
        (inbox_item_dir / "capture.json").write_text(
            json.dumps(capture_meta, indent=2), encoding="utf-8"
        )
        info["captured_sha"] = current_sha
        changed = True

    if changed:
        _save_session(sess_file, state)


def run_hook(hook_name: str, config: Config | None = None) -> int:
    """Execute a hook command, failing open (exit 0) on any error."""
    if _hooks_disabled():
        return 0
    try:
        cfg = config or Config()
        payload = _read_stdin_json()
        if hook_name == "pre-write":
            output = handle_pre_write(payload, cfg)
            if output:
                sys.stdout.write(output + "\n")
        elif hook_name == "searched":
            handle_searched(payload, cfg)
        elif hook_name == "track-file":
            handle_track_file(payload, cfg)
        elif hook_name == "capture":
            handle_capture(payload, cfg)
    except Exception:
        return 0
    return 0
