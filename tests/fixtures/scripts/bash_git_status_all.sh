#!/usr/bin/env bash
# Check git status and current branch across all repositories in a parent folder.
set -euo pipefail

ROOT="${1:-.}"

for dir in "$ROOT"/*/; do
  if [ -d "$dir/.git" ]; then
    branch=$(git -C "$dir" rev-parse --abbrev-ref HEAD)
    dirty=$(git -C "$dir" status --porcelain | wc -l | tr -d ' ')
    printf "%-30s branch=%-20s dirty=%s\n" "$(basename "$dir")" "$branch" "$dirty"
  fi
done
