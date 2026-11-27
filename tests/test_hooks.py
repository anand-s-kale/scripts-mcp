"""Tests for Claude Code hook handlers (allow/deny, capture, fail-open, speed)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts_mcp.config import Config
from scripts_mcp.hooks import (
    handle_capture,
    handle_pre_write,
    handle_searched,
    handle_track_file,
)


def test_hook_workflow_pre_write_searched_track_capture(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    session_id = "sess-123"

    new_py = tmp_path / "work" / "new_script.py"
    # Before find_script: pre-write denies new script
    deny_json = handle_pre_write(
        {"session_id": session_id, "tool_input": {"file_path": str(new_py)}}, cfg
    )
    assert deny_json is not None
    parsed = json.loads(deny_json)
    assert parsed["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Non-script file is always allowed
    assert (
        handle_pre_write(
            {"session_id": session_id, "tool_input": {"file_path": str(tmp_path / "README.md")}},
            cfg,
        )
        is None
    )

    # After find_script: pre-write allows new script
    handle_searched({"session_id": session_id}, cfg)
    assert (
        handle_pre_write(
            {"session_id": session_id, "tool_input": {"file_path": str(new_py)}}, cfg
        )
        is None
    )

    # Write script, track it, and capture on Stop
    new_py.parent.mkdir(parents=True, exist_ok=True)
    new_py.write_text("print('captured')\n", encoding="utf-8")
    handle_track_file(
        {
            "session_id": session_id,
            "cwd": str(new_py.parent),
            "tool_input": {"file_path": str(new_py)},
        },
        cfg,
    )
    handle_capture({"session_id": session_id, "cwd": str(new_py.parent)}, cfg)

    captured_dirs = list(cfg.inbox_dir.iterdir())
    assert len(captured_dirs) == 1
    assert (captured_dirs[0] / "script.py").is_file()
    meta = json.loads((captured_dirs[0] / "capture.json").read_text(encoding="utf-8"))
    assert meta["agent"] == "claude-code"


def test_hook_fail_open_and_env_disable(tmp_path: Path) -> None:
    # Bad JSON on stdin must fail open (exit 0, no stdout)
    proc = subprocess.run(
        [sys.executable, "-m", "scripts_mcp.hooks"],
        input="{not valid json",
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0

    # Escape hatch SCRIPTS_MCP_HOOKS=off
    exe_name = "scripts-mcp.exe" if sys.platform == "win32" else "scripts-mcp"
    env = {"SCRIPTS_MCP_HOOKS": "off", "SCRIPTS_MCP_HOME": str(tmp_path / ".scripts-mcp")}
    proc2 = subprocess.run(
        [
            str(Path(sys.executable).parent / exe_name),
            "hook",
            "pre-write",
        ],
        input=json.dumps({"session_id": "s1", "tool_input": {"file_path": str(tmp_path / "a.py")}}),
        text=True,
        capture_output=True,
        env=env,
    )
    assert proc2.returncode == 0
    assert proc2.stdout == ""
