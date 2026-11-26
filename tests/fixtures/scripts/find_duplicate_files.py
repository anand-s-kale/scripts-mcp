"""Find duplicate files in a directory tree by file size and SHA-256 hash."""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def find_duplicates(root: Path) -> list[list[Path]]:
    by_size: dict[int, list[Path]] = defaultdict(list)
    for path in root.rglob("*"):
        if path.is_file():
            by_size[path.stat().st_size].append(path)

    by_hash: dict[str, list[Path]] = defaultdict(list)
    for group in by_size.values():
        if len(group) > 1:
            for p in group:
                by_hash[sha256_file(p)].append(p)
    return [paths for paths in by_hash.values() if len(paths) > 1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Find duplicate files by SHA-256.")
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    for group in find_duplicates(args.root):
        print("DUPLICATE GROUP:")
        for p in group:
            print(f"  {p}")


if __name__ == "__main__":
    main()
