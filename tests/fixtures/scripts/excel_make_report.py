"""Make an Excel report with bold header row, auto column widths, and frozen top pane."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter


def load_rows(input_path: Path) -> list[dict[str, Any]]:
    """Load tabular records from JSON or CSV."""
    if input_path.suffix.lower() == ".json":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        return list(data)
    with input_path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_excel_report(rows: list[dict[str, Any]], out_path: Path, sheet_name: str) -> None:
    """Write rows to an Excel workbook with styled header and auto-sized columns."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_name
    if not rows:
        wb.save(out_path)
        return

    headers = list(rows[0].keys())
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for row in rows:
        ws.append([row.get(h, "") for h in headers])

    for col_idx, header in enumerate(headers, start=1):
        max_len = max([len(str(header))] + [len(str(r.get(header, ""))) for r in rows])
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 50)

    ws.freeze_panes = "A2"
    wb.save(out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build formatted Excel report from JSON or CSV.")
    parser.add_argument("--data", required=True, type=Path, help="Input JSON or CSV path.")
    parser.add_argument("--out", required=True, type=Path, help="Output .xlsx path.")
    parser.add_argument("--sheet", default="Report", help="Worksheet title.")
    args = parser.parse_args()
    rows = load_rows(args.data)
    write_excel_report(rows, args.out, args.sheet)


if __name__ == "__main__":
    main()
