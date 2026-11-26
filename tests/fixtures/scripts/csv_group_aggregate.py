"""Group and aggregate numeric columns in a CSV file by a category column."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path


def group_sum(csv_path: Path, group_col: str, value_col: str) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (row.get(group_col) or "unknown").strip()
            val_str = (row.get(value_col) or "0").strip()
            totals[key] += float(val_str)
    return dict(sorted(totals.items(), key=lambda kv: kv[1], reverse=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate a CSV column by group.")
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--group-by", required=True)
    parser.add_argument("--sum-col", required=True)
    args = parser.parse_args()
    for key, total in group_sum(args.csv_file, args.group_by, args.sum_col).items():
        print(f"{key:30s} {total:12.2f}")


if __name__ == "__main__":
    main()
