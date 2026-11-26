"""Batch resize PNG/JPG images in a directory to fit within max width and height."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image


def resize_images(src_dir: Path, out_dir: Path, max_size: tuple[int, int]) -> int:
    """Resize all images in src_dir preserving aspect ratio."""
    out_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for img_path in sorted(src_dir.iterdir()):
        if img_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            continue
        with Image.open(img_path) as img:
            copy = img.copy()
            copy.thumbnail(max_size)
            copy.save(out_dir / img_path.name)
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Resize images in a folder.")
    parser.add_argument("src_dir", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=1280)
    args = parser.parse_args()
    n = resize_images(args.src_dir, args.out_dir, (args.width, args.height))
    print(f"Resized {n} images")


if __name__ == "__main__":
    main()
