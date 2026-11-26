"""Fill placeholders in a Word (.docx) template from a JSON key-value mapping."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from docx import Document


def replace_placeholders(doc: Document, values: dict[str, str]) -> None:
    """Replace {{key}} tokens across paragraphs and table cells."""
    for para in doc.paragraphs:
        for key, val in values.items():
            token = f"{{{{{key}}}}}"
            if token in para.text:
                for run in para.runs:
                    if token in run.text:
                        run.text = run.text.replace(token, val)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for para in cell.paragraphs:
                    for key, val in values.items():
                        token = f"{{{{{key}}}}}"
                        if token in para.text:
                            para.text = para.text.replace(token, val)


def main() -> None:
    parser = argparse.ArgumentParser(description="Populate a Word template from JSON.")
    parser.add_argument("--template", required=True, type=Path, help="Input .docx template.")
    parser.add_argument("--data", required=True, type=Path, help="JSON key-value pairs.")
    parser.add_argument("--out", required=True, type=Path, help="Output .docx path.")
    args = parser.parse_args()

    values = json.loads(args.data.read_text(encoding="utf-8"))
    doc = Document(str(args.template))
    replace_placeholders(doc, {str(k): str(v) for k, v in values.items()})
    doc.save(str(args.out))


if __name__ == "__main__":
    main()
