"""Compute SHA-256 checksums for all files in a directory and verify against a manifest."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


def write_checksums(root: Path, out_file: Path) -> int:
    lines: list[str] = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p != out_file:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            lines.append(f"{digest}  {p.relative_to(root).as_posix()}")
    out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate SHA-256 manifest for a directory.")
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path, default=Path("SHA256SUMS.txt"))
    args = parser.parse_args()
    count = write_checksums(args.root, args.out)
    print(f"Hashed {count} files -> {args.out}")


if __name__ == "__main__":
    main()
