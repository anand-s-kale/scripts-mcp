"""Merge multiple PDF files in a directory or explicit list into a single PDF."""

from __future__ import annotations

import argparse
from pathlib import Path

from pypdf import PdfWriter


def merge_pdfs(inputs: list[Path], out_path: Path) -> int:
    """Append pages from all input PDFs and write out_path."""
    writer = PdfWriter()
    count = 0
    for pdf_path in inputs:
        writer.append(str(pdf_path))
        count += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as handle:
        writer.write(handle)
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge PDF files into one document.")
    parser.add_argument("--inputs", nargs="+", required=True, type=Path, help="Input PDF files.")
    parser.add_argument("--out", required=True, type=Path, help="Merged output PDF path.")
    args = parser.parse_args()
    merged = merge_pdfs(args.inputs, args.out)
    print(f"Merged {merged} PDFs -> {args.out}")


if __name__ == "__main__":
    main()
