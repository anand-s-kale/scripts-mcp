"""Extract emails, URLs, or custom regex matches from text files."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

PRESETS: dict[str, str] = {
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "url": r"https?://[^\s\"'<>]+",
    "ipv4": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
}


def extract_matches(text: str, pattern: str) -> list[str]:
    compiled = re.compile(PRESETS.get(pattern, pattern))
    return sorted(set(compiled.findall(text)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract regex/preset matches from a file.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--pattern", default="email", help="Preset (email/url/ipv4) or regex.")
    args = parser.parse_args()
    for match in extract_matches(args.file.read_text(encoding="utf-8"), args.pattern):
        print(match)


if __name__ == "__main__":
    main()
