"""Clean a CSV file: trim whitespace, drop empty rows, and deduplicate by key column."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path


def clean_csv(in_path: Path, out_path: Path, dedupe_col: str | None = None) -> tuple[int, int]:
    """Read CSV, normalize cells, deduplicate, and write cleaned CSV."""
    with in_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = [f.strip() for f in (reader.fieldnames or [])]
        cleaned: list[dict[str, str]] = []
        seen: set[str] = set()
        total = 0

        for raw_row in reader:
            total += 1
            row = {k.strip(): (v or "").strip() for k, v in raw_row.items() if k is not None}
            if not any(row.values()):
                continue
            if dedupe_col and dedupe_col in row:
                key = row[dedupe_col]
                if key in seen:
                    continue
                seen.add(key)
            cleaned.append(row)

    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(cleaned)
    return total, len(cleaned)


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean and deduplicate a CSV file.")
    parser.add_argument("--in", dest="in_path", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--dedupe-col", default=None, help="Column name to deduplicate on.")
    args = parser.parse_args()
    total, kept = clean_csv(args.in_path, args.out, args.dedupe_col)
    print(f"Cleaned {total} -> {kept} rows")


if __name__ == "__main__":
    main()
