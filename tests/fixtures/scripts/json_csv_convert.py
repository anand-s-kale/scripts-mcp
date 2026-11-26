"""Convert between JSON arrays and CSV files."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def json_to_csv(in_path: Path, out_path: Path) -> int:
    rows = json.loads(in_path.read_text(encoding="utf-8"))
    if not rows:
        out_path.write_text("", encoding="utf-8")
        return 0
    headers = list(rows[0].keys())
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def csv_to_json(in_path: Path, out_path: Path) -> int:
    with in_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    out_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert JSON <-> CSV.")
    parser.add_argument("--in", dest="in_path", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.in_path.suffix.lower() == ".json":
        n = json_to_csv(args.in_path, args.out)
    else:
        n = csv_to_json(args.in_path, args.out)
    print(f"Converted {n} records")


if __name__ == "__main__":
    main()
