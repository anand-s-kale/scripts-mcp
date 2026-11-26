"""Back up a SQLite database safely using sqlite3's online backup API."""

from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime
from pathlib import Path


def backup_sqlite(db_path: Path, out_dir: Path, keep: int = 14) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = out_dir / f"{db_path.stem}-{stamp}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    backups = sorted(out_dir.glob(f"{db_path.stem}-*.db"))
    for old in backups[:-keep]:
        old.unlink(missing_ok=True)
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description="Online SQLite backup with rotation.")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    dest = backup_sqlite(args.db, args.out_dir, args.keep)
    print(f"Backed up to {dest}")


if __name__ == "__main__":
    main()
