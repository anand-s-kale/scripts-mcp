# ScriptsMCP Agent Rules

- Read `PLAN.md` fully before making changes. Work only on the current phase.
- Do not change §2 decisions (D1–D10) without explicit owner approval and updating `PLAN.md`.
- Always keep runtime library data outside OneDrive (`%USERPROFILE%\.scripts-mcp\`). Never store SQLite databases or library files inside this OneDrive workspace.
- Use `pathlib.Path` and always quote paths in shell commands (this repository path contains spaces).
- Work on branch `agy/phase-<N>` (or the current phase branch). Do not push to or merge into `main`.
- Before finishing any task, run and pass:
  - `uv run ruff check`
  - `uv run mypy src`
  - `uv run pytest`
  - `uv run --all-extras mypy src app`
  - `uv run --all-extras pytest`
