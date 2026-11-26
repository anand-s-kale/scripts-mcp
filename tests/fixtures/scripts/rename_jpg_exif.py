"""Rename JPG/JPEG photos in a folder using their EXIF DateTimeOriginal tag."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from PIL import ExifTags, Image

DATE_TAG = next(k for k, v in ExifTags.TAGS.items() if v == "DateTimeOriginal")


def get_date_taken(img_path: Path) -> datetime:
    """Read EXIF DateTimeOriginal or fall back to file modification time."""
    with Image.open(img_path) as img:
        exif = img.getexif()
        raw = exif.get(DATE_TAG) if exif else None
    if isinstance(raw, str):
        return datetime.strptime(raw, "%Y:%m:%d %H:%M:%S")
    return datetime.fromtimestamp(img_path.stat().st_mtime)


def rename_photos(folder: Path, dry_run: bool = False) -> int:
    """Rename all JPG files in folder to YYYYMMDD_HHMMSS.jpg."""
    renamed = 0
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in {".jpg", ".jpeg"}:
            continue
        dt = get_date_taken(path)
        target = folder / f"{dt.strftime('%Y%m%d_%H%M%S')}{path.suffix.lower()}"
        if target != path and not target.exists():
            if not dry_run:
                path.rename(target)
            renamed += 1
    return renamed


def main() -> None:
    parser = argparse.ArgumentParser(description="Rename JPGs by EXIF date taken.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    count = rename_photos(args.folder, dry_run=args.dry_run)
    print(f"Renamed {count} photos")


if __name__ == "__main__":
    main()
