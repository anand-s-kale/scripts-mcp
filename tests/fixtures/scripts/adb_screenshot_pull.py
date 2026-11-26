"""Capture a screenshot from a connected Android device via adb and pull it locally."""

from __future__ import annotations

import argparse
import subprocess
from datetime import datetime
from pathlib import Path


def pull_android_screenshot(out_dir: Path, serial: str | None = None) -> Path:
    """Capture device screen to /sdcard and pull to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    remote = "/sdcard/screen_tmp.png"
    local = out_dir / f"screen_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"

    base = ["adb"] + (["-s", serial] if serial else [])
    subprocess.run([*base, "shell", "screencap", "-p", remote], check=True)
    subprocess.run([*base, "pull", remote, str(local)], check=True)
    subprocess.run([*base, "shell", "rm", remote], check=True)
    return local


def main() -> None:
    parser = argparse.ArgumentParser(description="Pull Android screenshot via adb.")
    parser.add_argument("--out-dir", type=Path, default=Path("."))
    parser.add_argument("--serial", default=None, help="Optional adb device serial.")
    args = parser.parse_args()
    saved = pull_android_screenshot(args.out_dir, args.serial)
    print(f"Saved screenshot: {saved}")


if __name__ == "__main__":
    main()
