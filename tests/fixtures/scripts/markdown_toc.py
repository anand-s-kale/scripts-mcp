"""Generate a GitHub-flavored Markdown Table of Contents from a Markdown file."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")


def slugify_heading(title: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", title.lower())
    return re.sub(r"[\s]+", "-", slug).strip("-")


def build_toc(md_path: Path, max_depth: int = 3) -> list[str]:
    toc: list[str] = []
    in_code = False
    for line in md_path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = HEADING_RE.match(line)
        if m and len(m.group(1)) <= max_depth:
            indent = "  " * (len(m.group(1)) - 1)
            title = m.group(2)
            toc.append(f"{indent}- [{title}](#{slugify_heading(title)})")
    return toc


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Markdown TOC.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--depth", type=int, default=3)
    args = parser.parse_args()
    print("\n".join(build_toc(args.file, args.depth)))


if __name__ == "__main__":
    main()
