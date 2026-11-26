"""Windows Task Scheduler registration for nightly curator runs."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TASK_NAME = "ScriptsMCP-NightlyCurator"


def resolve_scripts_mcp_exe() -> Path:
    """Locate the scripts-mcp executable in the active Python environment."""
    candidate = Path(sys.executable).parent / "scripts-mcp.exe"
    if candidate.is_file():
        return candidate
    return Path(sys.executable)


def build_schtasks_create_cmd(exe_path: Path | None = None) -> list[str]:
    """Build the schtasks /Create command for daily 02:00 curator execution."""
    exe = exe_path or resolve_scripts_mcp_exe()
    if exe.name.lower() == "scripts-mcp.exe":
        task_run = f'"{exe}" curate'
    else:
        task_run = f'"{exe}" -m scripts_mcp.cli curate'
    return [
        "schtasks",
        "/Create",
        "/TN",
        TASK_NAME,
        "/SC",
        "DAILY",
        "/ST",
        "02:00",
        "/TR",
        task_run,
        "/F",
    ]


def build_schtasks_delete_cmd() -> list[str]:
    """Build the schtasks /Delete command."""
    return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]


def install_schedule(*, dry_run: bool = False) -> list[str]:
    """Register the nightly Windows Task Scheduler job."""
    cmd = build_schtasks_create_cmd()
    if not dry_run:
        subprocess.run(cmd, check=True)
    return cmd


def uninstall_schedule(*, dry_run: bool = False) -> list[str]:
    """Remove the nightly Windows Task Scheduler job."""
    cmd = build_schtasks_delete_cmd()
    if not dry_run:
        subprocess.run(cmd, check=True)
    return cmd
