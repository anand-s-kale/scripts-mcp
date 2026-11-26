"""Summarize ERROR and CRITICAL lines from log files with frequency counts."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path

ERROR_RE = re.compile(r"\b(ERROR|CRITICAL|Exception|Traceback)\b(.*)")


def summarize_logs(paths: list[Path], top_n: int = 20) -> list[tuple[str, int]]:
    counts: Counter[str] = Counter()
    for path in paths:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = ERROR_RE.search(line)
            if match:
                normalized = re.sub(r"\d+", "<N>", match.group(0).strip())[:140]
                counts[normalized] += 1
    return counts.most_common(top_n)


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize top errors from log files.")
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()
    for msg, cnt in summarize_logs(args.logs, args.top):
        print(f"{cnt:5d}  {msg}")


if __name__ == "__main__":
    main()
