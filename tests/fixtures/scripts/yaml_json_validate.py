"""Validate YAML or JSON config files for syntax errors and required top-level keys."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml


def validate_config(path: Path, required_keys: list[str]) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
    else:
        data = yaml.safe_load(text)
    if not isinstance(data, dict):
        return ["Root element must be a mapping/object"]
    return [f"Missing required key: {k}" for k in required_keys if k not in data]


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate YAML/JSON config.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--require", nargs="*", default=[])
    args = parser.parse_args()
    errors = validate_config(args.file, args.require)
    if errors:
        for err in errors:
            print(f"ERROR: {err}")
        raise SystemExit(1)
    print("OK")


if __name__ == "__main__":
    main()
