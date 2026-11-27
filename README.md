# scripts-mcp

A local, self-growing library of working scripts that AI coding agents (**Claude Code**, **Antigravity**, **Codex**, **Gemini CLI**) search **before** writing a new script.

Instead of regenerating 150-line throwaway scripts from scratch, the agent gets compact no-code metadata, copies the closest working script on disk, and edits only the few lines that differ.

---

## Architecture

```
            ┌──────────── Claude Code / Antigravity / Codex / Gemini CLI ─────────────┐
            │  rule: "before writing a script, call find_script"                      │
            │  Claude Code hooks: block new script files until find_script was called │
            └───────────────┬────────────────────────────────────────┬────────────────┘
                            │ MCP (stdio)                            │ hook commands
                            ▼                                        ▼
                 ┌─────────────────────┐                 ┌────────────────────────┐
                 │  scripts-mcp server │                 │ scripts-mcp hook ...   │
                 │  (MCPServer, Python)│                 │ (capture candidates)   │
                 └──────────┬──────────┘                 └───────────┬────────────┘
                            │                                        │
                            ▼                                        ▼
        ┌───────────────────────────────────────────────────────────────────────────┐
        │  core library (`scripts_mcp`) — zero local ML models required             │
        │  store · ingest · tree-sitter chunk · FTS5 + agent catalog fallback       │
        │  secrets scan · MinHash dedupe · optional fastembed/sqlite-vec            │
        └──────────┬───────────────────────────────────────────────────┬────────────┘
                   ▼                                                   ▼
   ~/.scripts-mcp/library/...  (versioned files)           ~/.scripts-mcp/index.db
                   ▲                                                   ▲
                   └────────────── agent-first curator ────────────────┘
                                   Claude / Antigravity / Codex / Gemini (or opt-in Ollama)
```

---

## Key Features

- **8 Compact MCP Tools (`scripts`):** `find_script`, `get_script`, `copy_script`, `save_script`, `report`, `list_collections`, plus `curate_pending` and `apply_curation` for Agent-First curation. Replies are compact JSON with **no code by default** (`copy_script` copies files on disk).
- **Agent-First Search (Zero Local ML Models by Default):**
  - Core install runs on **Tree-sitter AST chunking + SQLite FTS5 BM25 + agent-supplied `synthetic_query` chunks** with a **compact `catalog` fallback** when BM25 misses, so the connected AI agent uses its own intelligence instead of downloading local ONNX/LLM models.
  - Optional `[local-embeddings]` extra adds `sqlite-vec` (`BAAI/bge-small-en-v1.5`) + RRF (`k=60`) + `fastembed` cross-encoder reranking (`Xenova/ms-marco-MiniLM-L-6-v2`).
- **AST Code Chunking:** `tree-sitter-language-pack` extracts top-level functions/classes across Python, JavaScript, TypeScript, Bash, and PowerShell, with a 60-line / 10-overlap sliding-window fallback.
- **Secret Scanning & Deduplication:** Every save is scanned in-memory (`detect-secrets` + explicit regexes); scripts with secrets are rejected. Deduplication combines normalized SHA-256, MinHash/LSH (128 permutations, 0.8 threshold), and summary cosine similarity (0.92).
- **Trust Gating & Versioning:** New scripts enter as `inbox`, promote to `trusted` on `report(worked=True)`, and flip to `broken` after 3 consecutive failures. Updates create immutable `v1/`, `v2/` snapshots with `meta.json` mirrors. A `based_on` update to a **trusted** script is stored as a *pending* version that agents are not served until you approve it in the desktop app.
- **Claude Code Hooks:** Import-light `pre-write`, `searched`, `track-file`, and `capture` hooks (`SCRIPTS_MCP_HOOKS=off` escape hatch).
- **Agent-First Curator (with Opt-In Ollama):** Defaults to your existing AI agent quota (`curate_pending`/`apply_curation` MCP tools, `/scripts-curate` skill, or headless `claude` / `agy` / `codex` / `gemini` CLI). Ollama (`--backend ollama`, `[ollama]` extra) remains available for offline nightly runs.
- **Optional Localhost Desktop App (`[ui]`):** `127.0.0.1`-only FastAPI + `pywebview` UI with per-launch `X-Scripts-Token` authentication covering Library, Script Detail & Diffs, Inbox, Proposals, Stats, and Settings/Taxonomy.

---

## Retrieval Evaluation (68 Queries, 32 Fixture Scripts)

Evaluated with `uv run --all-extras scripts-mcp eval retrieval --configs all` (`AGENT_MIN_SCORE=0.42`, `MIN_SCORE=0.08`, `RERANK_CANDIDATES=6`):

| Config | Recall@1 | Recall@3 | MRR | No-Match Acc | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `agent` (default) | **0.929** | **0.946** | **0.938** | **0.917** | 0.9 | **1.6** |
| `bm25` | 0.946 | 0.982 | 0.961 | 0.000 | 0.9 | 1.1 |
| `vector` | 0.982 | 1.000 | 0.991 | 0.000 | 6.8 | 7.6 |
| `hybrid` | 0.964 | 1.000 | 0.982 | 0.000 | 7.5 | 8.1 |
| `hybrid+rerank` | **0.964** | **0.964** | **0.964** | **1.000** | 67.6 | **74.3** |

---

## Quickstart

Requires **Python 3.11+** and **[uv](https://docs.astral.sh/uv/)**.

```powershell
# 1. Core install (zero local ML models, fast & lightweight)
uv sync

# Optional extras:
# uv sync --extra local-embeddings   # fastembed + sqlite-vec
# uv sync --extra ollama             # local Ollama curator client
# uv sync --extra ui                 # FastAPI + pywebview desktop app
# uv sync --all-extras               # everything

# 2. Load the 32 starter scripts as trusted
uv run scripts-mcp ingest tests/fixtures/scripts --trust trusted

# 3. Search from the CLI (default: agent mode)
uv run scripts-mcp search "excel report with bold headers"

# 4. Curate using your connected agent CLI (or export tasks JSON)
uv run scripts-mcp curate --dry-run
uv run scripts-mcp curate --export-tasks -
```

### Upgrading from an existing library

If you already built a library with `[local-embeddings]` (`chunks_vec`), a plain `uv sync` preserves your existing vector table and skips vector queries cleanly. To keep local hybrid+rerank search enabled after upgrading, run:

```powershell
uv sync --extra local-embeddings   # or: uv sync --all-extras
```

Set `SCRIPTS_MCP_SEARCH_MODE=hybrid+rerank` if you want local cross-encoder reranking instead of the default `agent` mode.

### Register as an MCP Server

- **Claude Code:**
  ```powershell
  claude mcp add scripts --scope user -e SCRIPTS_MCP_AGENT=claude-code -- uv run --directory "<PATH_TO_SCRIPTS_MCP>" scripts-mcp serve
  ```
- **Antigravity / Codex:** See snippets in [`integrations/`](integrations/).

---

## Development

```powershell
uv run ruff check
uv run mypy src
uv run pytest
uv run --all-extras mypy src app
uv run --all-extras pytest
```
