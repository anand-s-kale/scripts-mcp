"""Delete local git branches that have already been merged into main or dev."""

from __future__ import annotations

import argparse
import subprocess


def list_merged_branches(base: str) -> list[str]:
    """Return local branches already merged into base, excluding protected branches."""
    out = subprocess.check_output(["git", "branch", "--merged", base], text=True)
    protected = {"main", "master", "dev", base}
    branches: list[str] = []
    for line in out.splitlines():
        name = line.strip().lstrip("* ").strip()
        if name and name not in protected:
            branches.append(name)
    return branches


def cleanup_branches(base: str, dry_run: bool = False) -> list[str]:
    """Delete merged local branches."""
    targets = list_merged_branches(base)
    if not dry_run:
        for branch in targets:
            subprocess.run(["git", "branch", "-d", branch], check=True)
    return targets


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean up merged local git branches.")
    parser.add_argument("--base", default="main")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    removed = cleanup_branches(args.base, dry_run=args.dry_run)
    print(f"Merged branches ({'dry-run' if args.dry_run else 'deleted'}): {removed}")


if __name__ == "__main__":
    main()
