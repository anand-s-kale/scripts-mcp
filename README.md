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
        │  core library (`scripts_mcp`)                                             │
        │  store · ingest · tree-sitter chunk · fastembed · hybrid search + rerank  │
        │  secrets scan · MinHash/cosine dedupe · events                            │
        └──────────┬───────────────────────────────────────────────────┬────────────┘
                   ▼                                                   ▼
   ~/.scripts-mcp/library/...  (versioned files)           ~/.scripts-mcp/index.db
                   ▲                                                   ▲
                   └────────────── nightly curator (Task Scheduler) ───┘
                                   Ollama local model + FastAPI/pywebview UI
```

---

## Key Features

- **6 Compact MCP Tools (`scripts`):** `find_script`, `get_script`, `copy_script`, `save_script`, `report`, and `list_collections`. Replies are compact JSON with **no code by default** (`copy_script` copies files on disk).
- **Local Hybrid Search & Reranking:**
  - SQLite **FTS5 BM25** + **`sqlite-vec`** (`BAAI/bge-small-en-v1.5`, 384d via `fastembed` ONNX) fused with **Reciprocal Rank Fusion (RRF, k=60)**.
  - Cross-encoder reranking (`Xenova/ms-marco-MiniLM-L-6-v2`) with **sigmoid score normalization** before `MIN_SCORE` thresholding and trust boosts (`trusted` ×1.0, `inbox` ×0.7).
- **AST Code Chunking:** `tree-sitter-language-pack` extracts top-level functions/classes across Python, JavaScript, TypeScript, Bash, and PowerShell, with a 60-line / 10-overlap sliding-window fallback.
- **Secret Scanning & Deduplication:** Every save is scanned in-memory (`detect-secrets` + explicit regexes); scripts with secrets are rejected. Deduplication combines normalized SHA-256, MinHash/LSH (128 permutations, 0.8 threshold), and summary cosine similarity (0.92).
- **Trust Gating & Versioning:** New scripts enter as `inbox`, promote to `trusted` on `report(worked=True)`, and flip to `broken` after 3 consecutive failures. Updates create immutable `v1/`, `v2/` snapshots with `meta.json` mirrors.
- **Claude Code Hooks:** Import-light `pre-write`, `searched`, `track-file`, and `capture` hooks (`SCRIPTS_MCP_HOOKS=off` escape hatch).
- **Nightly Ollama Curator:** Backs up `index.db`, ingests `inbox/` with secret scanning and MeMo-inspired `synthetic_query` chunk expansion, clusters duplicates via Union-Find, generates sandbox-validated CLI generalisation proposals (`py_compile`, `ruff`, `--help` with 10s timeout), and writes daily reports.
- **Localhost Desktop App:** `127.0.0.1`-only FastAPI + `pywebview` UI with per-launch `X-Scripts-Token` authentication covering Library, Script Detail & Diffs, Inbox, Proposals, Stats, and Settings/Taxonomy.

---

## Retrieval Evaluation (68 Queries, 32 Fixture Scripts)

Evaluated with `uv run scripts-mcp eval retrieval --configs all` (`MIN_SCORE=0.08`, `RERANK_CANDIDATES=6`):

| Config | Recall@1 | Recall@3 | MRR | No-Match Acc | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `bm25` | 0.946 | 0.982 | 0.961 | 0.000 | 1.1 | 1.7 |
| `vector` | 0.982 | 1.000 | 0.991 | 0.000 | 12.1 | 14.2 |
| `hybrid` | 0.964 | 1.000 | 0.982 | 0.000 | 13.8 | 21.1 |
| `hybrid+rerank` | **0.964** | **0.964** | **0.964** | **1.000** | 233.9 | **378.3** |

---

## Quickstart

Requires **Python 3.11+** and **[uv](https://docs.astral.sh/uv/)**.

```powershell
# 1. Install dependencies
uv sync

# 2. Load the 32 starter scripts as trusted
uv run scripts-mcp ingest tests/fixtures/scripts --trust trusted

# 3. Search from the CLI
uv run scripts-mcp search "excel report with bold headers"

# 4. Launch the desktop UI
uv run scripts-mcp ui
```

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
uv run mypy src app
uv run pytest
```
