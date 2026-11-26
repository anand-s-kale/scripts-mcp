"""Archive a folder into a timestamped ZIP file, excluding common build/cache dirs."""

from __future__ import annotations

import argparse
import zipfile
from datetime import datetime
from pathlib import Path

DEFAULT_EXCLUDES = {".git", ".venv", "__pycache__", "node_modules", ".mypy_cache"}


def zip_folder(src_dir: Path, out_zip: Path | None = None) -> Path:
    if out_zip is None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_zip = src_dir.parent / f"{src_dir.name}-{stamp}.zip"
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in src_dir.rglob("*"):
            if any(part in DEFAULT_EXCLUDES for part in path.parts):
                continue
            if path.is_file():
                zf.write(path, path.relative_to(src_dir))
    return out_zip


def main() -> None:
    parser = argparse.ArgumentParser(description="Zip a folder excluding caches.")
    parser.add_argument("src_dir", type=Path)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    archive = zip_folder(args.src_dir, args.out)
    print(f"Created {archive}")


if __name__ == "__main__":
    main()
