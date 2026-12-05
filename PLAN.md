# Scripts MCP: Build Plan

> A local, self-growing library of working scripts that AI coding agents (Claude Code, Antigravity, Codex, Gemini CLI) search **before** writing a new script. The agent gets the closest script that already works, copies it, and changes a few lines instead of writing the whole thing again.

This document is the single source of truth for building the project. It is written to be handed to Antigravity one phase at a time. Every phase has: goal, files, exact behaviour, acceptance checks, and the roadmap topics it teaches.

---

## 0. Why this exists (the problem in numbers)

Agents write the same kinds of throw-away scripts again and again: make an Excel file, fill a Word template, rename files, call an API with retries, parse a CSV.

| | Without Scripts MCP | With Scripts MCP |
|---|---|---|
| Agent writes a 150-line script | ~1,500 **output** tokens, often ×2–3 with fix attempts | `find_script` call + reply: ~150 tokens |
| Getting the code into the project | Agent types it all out | Server copies the file. Agent types **nothing** |
| Adapting it | n/a | Agent edits 2–5 lines: ~50–150 output tokens |
| Reading the code | n/a | Optional; input tokens (cheaper, often cached) |

Output tokens are the expensive ones (about 5× input). The whole design is built around one rule:

> **The server never sends full code to the agent unless asked. It returns a short description plus a path, and copies files on disk.**

---

## 1. Scope

### In scope (v1, Phases 1–4)
- A script library stored on the local disk, outside OneDrive.
- A local MCP server (stdio) with tools to find, inspect, copy, save and rate scripts.
- Hybrid search: keyword (BM25) + meaning (embeddings) + reranking.
- Automatic capture of new scripts from Claude Code sessions (hooks).
- Rules files so Antigravity, Codex and Gemini CLI also use the server.
- An eval suite that measures search quality and tokens saved.
- A nightly curator that cleans, groups, describes and generalises scripts using a **local** small model (no cloud tokens).

### Later (Phases 5–6)
- A Windows desktop app to browse and manage the library.
- Fine-tuning the embedding model or the local model on your own usage data.

### Out of scope
- The server **running** scripts. Agents run scripts with their own shell, under their own permission system. This keeps the server simple and safe.
- Cloud sync or multi-user sharing.
- Storing secrets.

---

## 2. Key decisions (do not change without updating this file)

| # | Decision | Reason |
|---|---|---|
| D1 | **Python 3.11+**, managed with **uv** | Matches the Advanced Python track. uv 0.8 and Python 3.11 are already installed. |
| D2 | Library lives in `%USERPROFILE%\.scripts-mcp\`, **not** in this OneDrive folder | OneDrive sync locks and duplicates SQLite files and breaks them. The code lives in this repo; the data does not. |
| D3 | **One SQLite file** (`index.db`) holds metadata and the FTS5 keyword index; `sqlite-vec` vector index is **optional** (`[local-embeddings]`) | No extra database server. One file to back up, and zero native vector extension required in core mode. |
| D4 | **Agent-First intelligence (Graphify pattern)** by default: zero local ML/ONNX models required; `fastembed` is an optional extra (`[local-embeddings]`) | Any laptop or VM can run `scripts-mcp` with zero model downloads; the connected AI agent provides semantic reasoning via its own quota. |
| D5 | Default **`agent` search mode**: Tree-sitter AST + FTS5 BM25 + agent `synthetic_query` chunks + compact `catalog` fallback. Optional `hybrid+rerank` (RRF k=60 + cross-encoder) when `[local-embeddings]` is installed | Keyword + synthetic phrasings catch exact & paraphrased matches; when BM25 misses, the compact catalog lets the connected agent pick the best script using its own intelligence. |
| D6 | MCP replies are **compact JSON with no code by default** | This is where the token savings come from. |
| D7 | New scripts enter as `inbox` (untrusted). They become `trusted` only after a `report(worked=true)` or your approval | Never suggest a broken or unsafe script with confidence. |
| D8 | Every save is **secret-scanned**. Scripts with secrets are rejected | Agent scripts often hard-code API keys. |
| D9 | Scripts are **versioned**, never overwritten. The curator writes **proposals**, never edits trusted scripts in place | Nothing that worked is lost. |
| D10 | Curator defaults to **Agent-First** (connected agent via `curate_pending`/`apply_curation` MCP tools + skill, or headless CLI agents `claude` / `agy` / `codex` / `gemini` using existing quota). **Ollama** is opt-in (`--backend ollama`, `[ollama]` extra) | Uses existing agent subscriptions for intelligence instead of requiring a 6 GB local LLM; Ollama remains available for offline/air-gapped nightly runs. |

> D3, D4, D5 and D10 were revised on branch `agy/agent-first-intelligence` (Agent-First intelligence, optional local ML extras). **Approved by the owner on 2026-11-27.**

---

## 3. Architecture

```
            ┌──────────── Claude Code / Antigravity / Codex / Gemini CLI ─────────────┐
            │  rule: "before writing a script, call find_script"                      │
            │  Claude Code hooks: block new script files until find_script was called │
            └───────────────┬────────────────────────────────────────┬────────────────┘
                            │ MCP (stdio)                            │ hook commands
                            ▼                                        ▼
                 ┌─────────────────────┐                 ┌────────────────────────┐
                 │  scripts-mcp server │                 │ scripts-mcp hook ...   │
                 │  (FastMCP, Python)  │                 │ (capture candidates)   │
                 └──────────┬──────────┘                 └───────────┬────────────┘
                            │                                        │
                            ▼                                        ▼
        ┌───────────────────────────────────────────────────────────────────────────┐
        │  core library (python package `scripts_mcp`)                              │
        │  store · ingest · chunk · embed · search (bm25 + vector + RRF + rerank)    │
        │  secrets scan · dedupe · events                                            │
        └──────────┬───────────────────────────────────────────────────┬────────────┘
                   ▼                                                   ▼
   %USERPROFILE%\.scripts-mcp\library\...  (files)        %USERPROFILE%\.scripts-mcp\index.db
                   ▲                                                   ▲
                   └────────────── nightly curator (Task Scheduler) ───┘
                                   Agent-First curator (connected agent / CLI / opt-in Ollama)
```

---

## 4. Tech stack (exact packages)

| Purpose | Package | Notes |
|---|---|---|
| MCP server | `mcp` (official Python SDK) | `from mcp.server.fastmcp import FastMCP` |
| CLI | `typer` | `scripts-mcp serve / ingest / search / curate / eval / hook` |
| Data models | `pydantic` v2 | All tool inputs and outputs |
| Vector index (optional `[local-embeddings]`) | `sqlite-vec` | `import sqlite_vec; sqlite_vec.load(conn)`; `vec0` virtual table (optional) |
| Keyword index | SQLite **FTS5** (built in) | `bm25()` ranking (always enabled) |
| Embeddings (optional `[local-embeddings]`) | `fastembed` → `TextEmbedding` | Optional `BAAI/bge-small-en-v1.5` (384 dims) for `vector`/`hybrid` modes |
| Reranker (optional `[local-embeddings]`) | `fastembed` → `TextCrossEncoder` | Optional `Xenova/ms-marco-MiniLM-L-6-v2` for `hybrid+rerank` |
| Code chunking | `tree-sitter-language-pack` | `get_parser("python")` etc. Fallback: line windows |
| Near-duplicates | `datasketch` | MinHash + LSH |
| Secret scan | `detect-secrets` | Plus a few regexes (see §9) |
| Curator LLM | Connected AI agent (MCP / `claude` / `agy` / `codex` / `gemini`) or optional `ollama` (`[ollama]`) | Agent-First by default; Ollama opt-in |
| Dev | `pytest`, `pytest-asyncio`, `ruff`, `mypy`, `httpx` | |
| Desktop app (optional `[ui]`, Phase 5) | `fastapi`, `uvicorn`, `pywebview` | Python-only Windows app |

Before Phase 2, write a 20-line spike script that checks `sqlite-vec` loads on this Windows Python (`conn.enable_load_extension(True)` must be allowed). If it fails, switch the vector index to **LanceDB** and record that as decision D3b in this file.

---

## 5. Repository layout (this folder)

```
ScriptsMCP/
├─ PLAN.md                      ← this file
├─ AGENTS.md                    ← short rules for coding agents working ON this repo (Phase 1)
├─ pyproject.toml               ← uv project, entry point `scripts-mcp = scripts_mcp.cli:app`
├─ src/scripts_mcp/
│  ├─ __init__.py
│  ├─ config.py                 ← paths, model names, thresholds (env overrides)
│  ├─ models.py                 ← pydantic: ScriptMeta, Version, SearchHit, events
│  ├─ db.py                     ← SQLite connection, schema creation, migrations
│  ├─ store.py                  ← add / get / list / version / copy files
│  ├─ secrets.py                ← secret scanning
│  ├─ ingest.py                 ← file → meta → chunks → index (one pipeline)
│  ├─ chunking.py               ← tree-sitter chunker + fallback
│  ├─ embed.py                  ← embedding + reranker wrappers (lazy-loaded)
│  ├─ search.py                 ← bm25, vector, RRF, rerank, filters
│  ├─ dedupe.py                 ← exact hash + MinHash + cosine
│  ├─ server.py                 ← FastMCP tools
│  ├─ hooks.py                  ← Claude Code hook handlers
│  ├─ curator/                  ← Phase 4
│  │  ├─ __init__.py
│  │  ├─ describe.py
│  │  ├─ group.py
│  │  ├─ generalise.py
│  │  └─ run.py
│  ├─ evals/                    ← Phase 3
│  │  ├─ retrieval.py
│  │  └─ tokens.py
│  └─ cli.py
├─ tests/
│  ├─ fixtures/scripts/         ← 30+ realistic sample scripts (py, ps1, js)
│  └─ test_*.py
├─ evals/
│  ├─ retrieval.jsonl           ← query → expected script id
│  └─ results/                  ← dated eval reports (markdown)
├─ integrations/
│  ├─ claude-code/settings.hooks.json
│  ├─ claude-code/CLAUDE.snippet.md
│  ├─ antigravity/mcp_config.snippet.json
│  ├─ antigravity/GEMINI.snippet.md
│  ├─ codex/config.snippet.toml
│  └─ codex/AGENTS.snippet.md
└─ app/                         ← Phase 5 (desktop app)
```

## 6. Data layout on disk

```
%USERPROFILE%\.scripts-mcp\
├─ index.db
├─ library\
│  └─ <collection>\<slug>\
│     ├─ meta.json              ← mirror of the DB row (so the library survives a lost DB)
│     ├─ v1\script.py
│     ├─ v2\script.py
│     └─ tests\test_script.py   ← optional, added by curator
├─ inbox\<sha256-12>\script.ext + capture.json   ← captured, not yet ingested
├─ proposals\<id>\               ← curator suggestions waiting for approval
├─ state\sessions\<session_id>.json              ← hook state per agent session
├─ logs\server.log, curator.log
└─ backups\index-YYYYMMDD.db
```

`slug` = lower-case, `a-z0-9-`, max 60 chars, unique inside a collection.
`id` = `<collection>/<slug>` (for example `excel/make-report`), fixed at creation. IDs never change. The script's folder (`library\<id>\`, holding its versions and `meta.json`) is tied to the id. `collection` is a **label**: regrouping changes the label in the DB and in `meta.json`, never the id or the folder (decided 2026-11-27, review item P4). `rebuild-index` keeps the newest `meta.json` per id, so libraries regrouped by older code recover the right collection.

---

## 7. Database schema (`db.py`)

```sql
CREATE TABLE scripts (
  id            TEXT PRIMARY KEY,          -- 'excel/make-report'
  collection    TEXT NOT NULL,
  slug          TEXT NOT NULL,
  title         TEXT NOT NULL,             -- 'Make an Excel report with header row'
  description   TEXT NOT NULL,             -- <= 300 chars, plain English
  language      TEXT NOT NULL,             -- python | powershell | javascript | typescript | bash | batch
  usage         TEXT,                      -- 'python script.py --data in.json --out out.xlsx'
  params_json   TEXT,                      -- [{"name":"--out","type":"path","default":null,"help":"..."}]
  deps_json     TEXT,                      -- [{"name":"openpyxl","version":">=3.1"}]
  tags_json     TEXT,                      -- ["excel","report","openpyxl"]
  trust         TEXT NOT NULL DEFAULT 'inbox',  -- inbox | trusted | deprecated | broken
  current_ver   INTEGER NOT NULL DEFAULT 1,
  source        TEXT,                      -- 'claude-code' | 'antigravity' | 'manual' | 'curator'
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  uses          INTEGER NOT NULL DEFAULT 0,
  successes     INTEGER NOT NULL DEFAULT 0,
  failures      INTEGER NOT NULL DEFAULT 0,
  last_success  TEXT
);

CREATE TABLE versions (
  script_id   TEXT NOT NULL REFERENCES scripts(id),
  ver         INTEGER NOT NULL,
  path        TEXT NOT NULL,               -- absolute path to the file
  sha256      TEXT NOT NULL,
  lines       INTEGER NOT NULL,
  created_at  TEXT NOT NULL,
  note        TEXT,
  PRIMARY KEY (script_id, ver)
);

CREATE TABLE chunks (
  chunk_id    INTEGER PRIMARY KEY,
  script_id   TEXT NOT NULL REFERENCES scripts(id),
  ver         INTEGER NOT NULL,
  kind        TEXT NOT NULL,               -- 'summary' | 'function' | 'class' | 'module' | 'window' | 'synthetic_query'
  name        TEXT,                        -- function/class name if any
  start_line  INTEGER, end_line INTEGER,
  text        TEXT NOT NULL                -- text that was embedded
);

CREATE VIRTUAL TABLE chunks_fts USING fts5(text, name, content='chunks', content_rowid='chunk_id');
CREATE VIRTUAL TABLE chunks_vec USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[384]);

CREATE TABLE aliases   (old_id TEXT PRIMARY KEY, new_id TEXT NOT NULL);
CREATE TABLE events (                       -- every tool call; feeds evals and fine-tuning
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, agent TEXT, session_id TEXT,
  kind TEXT NOT NULL,                       -- find | get | copy | save | report
  query TEXT, script_id TEXT, payload_json TEXT
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);  -- schema_version, embed_model, dims
```

Rules:
- `meta.embed_model` and `meta.dims` are stored. If `config` names a different model, the server refuses to start and tells you to run `scripts-mcp reindex`.
- Keep FTS in sync with triggers or with explicit insert/delete in `ingest.py` (pick one, and test it).

---

## 8. MCP tools (`server.py`), the contract

Server name: **`scripts`**. Transport: stdio. All replies are compact JSON (no indentation). Descriptions are cut to 300 chars.

### 8.1 `find_script`
```
find_script(task: str, language: str | None = None, collection: str | None = None,
            top_k: int = 3, include_inbox: bool = False) -> {hits: [...], hint: str}
```
Each hit:
```json
{"id":"excel/make-report","title":"Make an Excel report with header row","language":"python",
 "description":"Writes rows from JSON/CSV to .xlsx with bold header, auto column width, freeze pane.",
 "usage":"python script.py --data in.json --out out.xlsx --sheet Report",
 "params":["--data","--out","--sheet"],"deps":["openpyxl>=3.1"],
 "trust":"trusted","success_rate":0.92,"score":0.81,"lines":74}
```
- `hint` is one line, e.g. `"Use copy_script(id, dest_dir) then edit; do not retype the code."` or `"No good match (best score 0.21). Write a new script, then call save_script."`
- **No-match threshold**: if the best rerank score is below `config.MIN_SCORE` (start at 0.35, tune in Phase 3), return `hits: []` and the "write a new one" hint. Returning a weak match costs more tokens than it saves.
- **Score normalization & ranking boosts**: Normalize raw cross-encoder logits (e.g. from `ms-marco-MiniLM-L-6-v2`) with a sigmoid (`1 / (1 + exp(-logit))`) into `(0, 1)` **before** applying `MIN_SCORE` and multiplicative trust boosts (`trusted` ×1.0, `inbox` ×0.7, `broken` excluded, `deprecated` excluded), so negative logits never invert the ranking; add a small boost for `success_rate` and recency. Keep the formula in `search.py` with constants in `config.py`.
- Logs a `find` event with the query and the returned ids.
- **Auto-copy (B, approved by the owner 2026-12-05):** optional `dest_dir`. In `agent` mode, when the top hit is `trusted`, scores ≥ `AUTO_COPY_MIN_SCORE` (0.6) and leads the runner-up by ≥ `AUTO_COPY_MARGIN` (0.1), the server copies it (same rules as `copy_script`) and adds `copied_id`, `copied{path,usage,deps,next}` to the reply; saves one model round trip. Copy failures (for example an existing file) never fail the find: they appear as `copy_error`. Without `dest_dir`, behaviour is unchanged. Thresholds are untuned; calibrate with the Phase 3 eval.

### 8.2 `get_script`
```
get_script(id: str, include_code: bool = False, version: int | None = None) -> {...meta, path, code?}
```
Returns full metadata and the absolute path. Code only when `include_code=True`, capped at `config.MAX_CODE_LINES` (400).

### 8.3 `copy_script`
```
copy_script(id: str, dest_dir: str, filename: str | None = None, overwrite: bool = False)
  -> {"path": "...", "usage": "...", "deps": [...], "next": "Edit only what differs, then run it."}
```
- Copies the current version into `dest_dir` (created if missing). Never overwrites unless `overwrite=True`.
- Also copies `tests/` if `with_tests` is added later. Not in v1.
- Increments `uses`. Logs a `copy` event.
- Rejects `dest_dir` inside `%USERPROFILE%\.scripts-mcp\` (agents must not edit the library directly).

### 8.4 `save_script`
```
save_script(path: str, title: str, description: str, language: str | None = None,
            collection: str | None = None, usage: str | None = None,
            params: list[str] | None = None, task: str | None = None,
            based_on: str | None = None,
            synthetic_queries: list[str] | None = None,
            entities: list[str] | None = None) -> {"id": "...", "status": "inbox" | "new_version" | "duplicate" | "rejected", "reason": "..."}
```
Pipeline (`ingest.py`), in this order:
1. Read the file. Reject if > 2,000 lines or binary.
2. **Secret scan** (§9). If anything is found → `rejected` and list the line numbers (never the values).
3. Detect language from extension if not given.
4. Extract deps (Python: imports minus stdlib, via `sys.stdlib_module_names`; JS: `require`/`import`; PowerShell: `Import-Module`).
5. **Dedupe** (§10). Exact hash match → `duplicate` + existing id. If `based_on` is explicitly provided and valid → save as a **new version** of that script. If the parent is `trusted`, the new version is stored but only **pending** (`status: "pending_version"`, `meta.pending`): search, `get_script` and `copy_script` keep serving the trusted current version until the owner approves it in the desktop app (Script detail → Approve / Reject, with a diff). Untrusted parents update directly. No MCP tool can promote a pending version (decided 2026-11-27, review item P3). Accepting a generalise proposal in the app counts as approval. Other near-duplicates → save as `inbox` linked to the candidate so the Phase 4 curator can propose a merge (never silently version an unrelated script). Otherwise a new script.
6. If `collection` is missing, put it in `uncategorised` (the curator moves it later).
7. Write files + `meta.json`, chunk, embed, index. Status `inbox`.

### 8.5 `report`
```
report(id: str, worked: bool, notes: str | None = None, changed_lines: int | None = None) -> {"ok": true}
```
Updates `successes`/`failures`/`last_success`. An `inbox` script becomes `trusted` after its first `worked=true`. 3 failures in a row with no success after → `broken`.

### 8.6 `list_collections`
```
list_collections() -> [{"collection":"excel","count":12}, ...]
```

### 8.7 `curate_pending` & `apply_curation` (Agent-First Curation)
```
curate_pending(max_items: int = 10) -> {taxonomy, inbox, uncategorised, generalise, rejected_inbox}
apply_curation(results_json: str, dry_run: bool = False) -> {ingested, grouped, proposed_collections, generalise, errors}
```
Allows the connected AI agent (Claude Code, Antigravity, Codex) to curate pending inbox scripts, assign collections, generate `synthetic_queries` + `entities`, and propose safe CLI generalisations using its own quota (Graphify pattern), without needing Ollama or local LLMs.

### Tool descriptions (these text strings matter, they are what the agent reads)
Write each tool's docstring so a model knows **when** to call it. Example for `find_script`:
> "Search the user's library of scripts that already work. Call this BEFORE writing any new script or one-off automation (Python, PowerShell, JS, shell). If a hit fits, call copy_script and edit the copy instead of writing code from scratch."

Keep all six docstrings under ~400 tokens in total. Tool definitions are loaded into every session.

---

## 9. Secret scanning (`secrets.py`)

- Run `detect-secrets` scan on the content in memory.
- Add regexes: `sk-[A-Za-z0-9]{20,}`, `AKIA[0-9A-Z]{16}`, `ghp_[A-Za-z0-9]{36}`, `AIza[0-9A-Za-z\-_]{35}`, `xox[baprs]-`, `-----BEGIN .*PRIVATE KEY-----`, `password\s*=\s*['"][^'"]+['"]`, connection strings with `Password=`.
- Output: list of `{line, kind}`. **Never log or return the matched value.**
- Tests: one fixture per pattern, plus false-positive fixtures (`password = os.environ["X"]` must pass).

---

## 10. Dedupe (`dedupe.py`)

1. **Exact**: sha256 of normalised text (strip trailing whitespace, unify line endings).
2. **Near**: MinHash (128 permutations) on 5-token shingles of code with comments removed; LSH threshold **0.8**.
3. **Semantic**: cosine similarity of the `summary` chunk embeddings **≥ 0.92**.
- Near or semantic match in the same language → candidate for "new version" or "merge" (the curator decides in Phase 4; `save_script` only links them with `based_on`).
- Thresholds live in `config.py` and are tuned with the eval set.

---

## 11. Chunking and embedding (`chunking.py`, `embed.py`)

For every script version create:
1. **One `summary` chunk** (the most important one):
   `"{title}\n{description}\nLanguage: {language}\nUsage: {usage}\nParams: {params}\nDeps: {deps}\nTags: {tags}"`
2. **One chunk per top-level function/class** (tree-sitter), text = `"{name}\n{docstring}\n{signature}\n{first 30 lines of body}"`.
3. **Fallback** when no parser or no functions: windows of 60 lines with 10 lines overlap.
4. Do not create code chunks for files under 40 lines. The summary chunk is enough.
5. **Phase 4 `synthetic_query` chunk** (MeMo-inspired index-time query expansion): the curator generates 3–5 natural-language trigger phrasings plus surfaced library/entity aliases per script and indexes them alongside `summary` in `chunks_fts` and `chunks_vec`.

Embedding:
- Lazy-load models on the first search (keeps server start under 1 s). Cache model files in `%USERPROFILE%\.scripts-mcp\models\` (`cache_dir` argument).
- bge models: prefix queries with `"Represent this sentence for searching relevant passages: "` only if the eval shows it helps. Test both ways. *(Phase 3 eval: identical Recall@3 = 0.964 with or without prefix, so `query_prefix = ""`.)*
- Batch embed during ingest (batch 32).

Search (`search.py`):
- **Default `agent` mode** (zero local ML models):
  1. BM25 top 30 from `chunks_fts` (across `summary`, AST `function`/`class`/`window`, and `synthetic_query` chunks; filter stopwords, escape FTS5 special characters).
  2. Absolute confidence = `0.65 * query_term_coverage + 0.35 * bm25_conf` + trust/success/recency boosts; cut by `AGENT_MIN_SCORE = 0.42` (calibrated in Phase 3b).
  3. **Catalog fallback**: if `hits == []` (no match above `AGENT_MIN_SCORE`), attach up to `config.catalog_fallback_limit` (default 12, ranked by query relevance) compact `CatalogEntry(id, language, title, tags)` rows so the connected AI agent can semantically match using its own intelligence.
- **Optional `hybrid+rerank` mode** (requires `[local-embeddings]`):
  1. BM25 top 30 + Vector top 30 from `chunks_vec` (`WHERE embedding MATCH ? AND k = 30`).
  2. **RRF** per chunk: `score = Σ 1/(60 + rank)`; then roll up to scripts (max over chunks).
  3. Take top 6 scripts (`RERANK_CANDIDATES = 6`, tuned in Phase 3 for `< 400 ms` CPU p95). Rerank `(query, summary_chunk_text)` with the cross-encoder.
  4. Apply filters (language, collection, trust) and boosts; cut by `MIN_SCORE = 0.08` (tuned in Phase 3 on sigmoid-normalized `ms-marco-MiniLM-L-6-v2` logits); return `top_k`.
  5. Target latency: **p95 < 400 ms** on 1,000 scripts after models are warm.

---

## 12. Integrations (how agents are made to use it)

### 12.1 Register the server

**Claude Code** (user scope, all projects):
```powershell
claude mcp add scripts --scope user -- uv run --directory "<PATH_TO_SCRIPTS_MCP>" scripts-mcp serve
```

**Antigravity**: Agent panel → `...` → MCP Servers → Manage → View raw config (`mcp_config.json`). Add:
```json
{
  "mcpServers": {
    "scripts": {
      "command": "uv",
      "args": ["run", "--directory", "<PATH_TO_SCRIPTS_MCP>", "scripts-mcp", "serve"],
      "env": { "SCRIPTS_MCP_AGENT": "antigravity" }
    }
  }
}
```
(Check the menu path in your Antigravity version. The JSON shape is the standard `mcpServers` format.)

**Codex** (`~/.codex/config.toml`):
```toml
[mcp_servers.scripts]
command = "uv"
args = ["run", "--directory", "<PATH_TO_SCRIPTS_MCP>", "scripts-mcp", "serve"]
env = { SCRIPTS_MCP_AGENT = "codex" }
```

`SCRIPTS_MCP_AGENT` is written into every event, so you can compare agents later. For Claude Code, add `-e SCRIPTS_MCP_AGENT=claude-code` to the `claude mcp add` command.

> Once the package is stable, install it as a tool (`uv tool install .`) and use the command `scripts-mcp serve` directly. That is faster to start and does not depend on the OneDrive path.

### 12.2 Rules text (all agents)
Put this in `~/.claude/CLAUDE.md`, Antigravity's global rules (`GEMINI.md`), and Codex `AGENTS.md`:
```markdown
## Scripts library (scripts MCP)
- Before writing any new script or one-off automation (Python, PowerShell, JS, shell), call `find_script` with a one-line description of the task.
- If a hit fits: `copy_script(id, <project dir>)`, then edit only what differs. Do not retype or re-read the whole script unless you need to.
- If nothing fits: write the script. Once it has run successfully, call `save_script` with a clear title, a one-line description and its usage line.
- After running a copied script, call `report(id, worked=...)`.
- Never put secrets in scripts. Read them from environment variables.
```

### 12.3 Claude Code hooks (enforcement + auto-capture)
Claude Code only (other agents rely on the rules text). File: `integrations/claude-code/settings.hooks.json`, merged into `~/.claude/settings.json`:
```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Write",
        "hooks": [{ "type": "command", "command": "scripts-mcp hook pre-write" }] }
    ],
    "PostToolUse": [
      { "matcher": "mcp__scripts__find_script",
        "hooks": [{ "type": "command", "command": "scripts-mcp hook searched" }] },
      { "matcher": "Write|Edit",
        "hooks": [{ "type": "command", "command": "scripts-mcp hook track-file" }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "scripts-mcp hook capture" }] }
    ]
  }
}
```
Each hook reads the hook JSON from **stdin** (`session_id`, `cwd`, `tool_name`, `tool_input`, …).

| Hook | Behaviour |
|---|---|
| `pre-write` | If `tool_input.file_path` has a script extension (`.py .ps1 .psm1 .js .mjs .ts .sh .bat .cmd`) **and** the file does not exist yet **and** `state/sessions/<session_id>.json` has no `searched: true` → print `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"Call find_script first: a working script for this may already exist. If nothing fits, writing a new file is allowed afterwards."}}` and exit 0. Otherwise exit 0 with no output. **Must never crash**: on any error, exit 0 silently (fail open). |
| `searched` | Set `searched: true` in the session state file. |
| `track-file` | If the path is a script file outside the library, add it to `candidates` in the session state, with its sha256. |
| `capture` | For each candidate that still exists and was not captured at this sha: copy it to `inbox\<sha12>\` with `capture.json` `{session_id, cwd, original_path, agent:"claude-code", captured_at}`. **Do not ingest here** (hooks must finish in < 1 s). The curator ingests the inbox. |

Hook speed rule: the hook commands must **not** import `fastembed` or open models. Keep `hooks.py` import-light. Measure: each hook < 300 ms. On Windows, invoke the installed `.venv\Scripts\scripts-mcp.exe` (or `uv tool install -e .`) directly in `settings.hooks.json` rather than `uv run` on every hook call so startup stays under 300 ms.

Escape hatch: environment variable `SCRIPTS_MCP_HOOKS=off` disables all hooks.

---

## 13. Curator (Phase 4): the "nightly clean-up"

Runs `scripts-mcp curate` from **Windows Task Scheduler** (or interactively via the `/scripts-curate` skill + `curate_pending`/`apply_curation` MCP tools).

By default (`--backend auto`), the curator uses an available **AI agent CLI** (`claude` → `agy` → `codex` → `gemini`) so it runs on your existing agent quota without a 6 GB local LLM. **Ollama** (`qwen2.5-coder:7b` / `3b`) remains available as an opt-in backend (`--backend ollama`, requires `[ollama]` extra). All prompts ask for **JSON output** and are validated with pydantic. On invalid JSON: retry once, then skip and log.

Steps, in order (each one is a separate function, can run alone with `--step`):

1. **Backup**: copy `index.db` to `backups\` (keep the last 14).
2. **Ingest inbox**: run `save_script` logic on each inbox item. Ask the model for `title`, `description` (≤ 300 chars), `usage`, `params`, `tags`, `collection` from the fixed taxonomy (step 3), plus 3–5 synthetic user queries and surfaced entities/libraries (MeMo-style index-time query expansion) stored as a `synthetic_query` chunk. Secret-scan first; rejected items move to `inbox\_rejected\`.
3. **Group into collections**: taxonomy file `%USERPROFILE%\.scripts-mcp\taxonomy.yaml` (seed: `excel, word, pdf, csv-data, files-folders, http-api, web-scraping, git, windows-system, powershell-admin, images, text-processing, database, testing, android-adb, ai-llm, misc`). The model picks one. A new collection is only **proposed**, never created by itself.
4. **Find duplicates**: MinHash + cosine (§10) over all trusted + inbox scripts. Union-find to build duplicate groups. For each group, write a **merge proposal** (keep the one with the best success rate; others → `deprecated` with an alias).
5. **Generalise** (the "Hello World → Anand" step): for trusted scripts with hard-coded literals (paths, names, sheet titles, URLs), ask the model to turn them into CLI arguments with the old values as defaults. Write the result into `proposals\<id>\` with a diff. **Only auto-accept** if: it parses (ruff), the existing test passes, and a dry-run `--help` works. Otherwise leave it for your review.
6. **Write tests**: for trusted scripts without tests, generate a minimal smoke test (imports, `--help` exits 0). Store in the script's `tests\`.
7. **Health**: mark scripts whose deps can't be resolved; recompute success rates; flag scripts not used in 180 days.
8. **Report**: write `logs\curator-YYYYMMDD.md`: what was ingested, rejected, proposed and auto-accepted.

Safety rules for the curator:
- It **never** runs a script except `python -m py_compile`, `ruff check`, and `script --help` in a subprocess with a **10 s timeout**, inside a temporary copy folder, with no network when you can manage it (Phase 4b: a Windows Sandbox or Docker runner is a later upgrade).
- It never edits a trusted version. Accepted proposals become **new versions**.

---

## 14. Evals (Phase 3): prove it works

### 14.1 Retrieval eval (`evals/retrieval.jsonl`)
- Build **≥ 60 queries** over the 30+ fixture scripts. Write them the way you'd actually ask an agent: "excel with bold headers from a list of dicts", "rename all jpgs by date taken", "retry an http call 3 times". Include **10 queries with no correct answer** (expected `null`).
- Line format: `{"query": "...", "expected": "excel/make-report", "language": null}`
- Metrics: **Recall@1, Recall@3, MRR**, **no-match accuracy** (did it correctly return nothing?), p50/p95 latency.
- Compare configs in one run: `bm25`, `vector`, `hybrid`, `hybrid+rerank`, two embedding models, with/without query prefix.
- Output: `evals/results/YYYY-MM-DD-retrieval.md` with a table.
- **Targets for v1:** Recall@3 ≥ 0.90, no-match accuracy ≥ 0.80, p95 < 400 ms.
- Use the results to set `MIN_SCORE` and the dedupe thresholds. Write the chosen values back into §11/§10 of this file.

### 14.2 Token eval (`evals/tokens.py`)
- Pick **10 real tasks** that need a script (5 that have a library match, 5 that don't).
- Run each task twice in Claude Code: with the `scripts` server disabled, and enabled. Same prompt, fresh session.
- Read token usage from the Claude Code session transcripts (`~/.claude/projects/<project>/*.jsonl`; each assistant message has `usage.input_tokens`, `usage.output_tokens`, cache fields). Sum per session.
- Report: output tokens, input tokens, total, number of turns, and pass/fail of the task.
- **Target:** ≥ 50% fewer output tokens on tasks with a match, and no more than +10% total tokens on tasks without a match (the cost of a search that finds nothing).

---

## 15. Desktop app (Phase 5)

- `app/` = FastAPI backend reusing `scripts_mcp` core, plus a small HTML/JS frontend, shown in a native window with **pywebview**. Packaged later with PyInstaller.
- Look: reuse your **ScriptManager Design System** artifact (colours, type, components).
- Screens:
  1. **Library**: collections sidebar, search box (same hybrid search), list with trust badge, success rate, last used.
  2. **Script detail**: code viewer, versions with diff, usage, deps, events history, buttons: Trust / Deprecate / Mark broken / Open folder.
  3. **Inbox**: captured scripts waiting; approve, edit metadata, reject.
  4. **Proposals**: curator merges and generalisations with side-by-side diff; Accept / Reject.
  5. **Stats**: searches per day, hit rate, copies, estimated tokens saved, top scripts, agents compared.
  6. **Settings**: models, thresholds, curator schedule, taxonomy editor.
- Backend binds to `127.0.0.1` only, random port, with a per-launch token. Requests with a `Host` other than `127.0.0.1`/`localhost` are refused (DNS rebinding). The token is passed in the launch URL fragment (`#token=…`, never sent to the server) and is not embedded in served HTML (review item P2).

## 16. Fine-tuning (Phase 6, optional)
After ~3 months of use, `events` holds real `(query → copied script → worked)` triples.
- Export them as training pairs; keep 20% as a test set.
- Option A — **Embedding / Curator LoRA**: Fine-tune the embedding model (sentence-transformers, contrastive loss with hard negatives taken from wrong top hits), **or** a LoRA on the curator model for better descriptions.
- Option B — **MeMo-style Memory Model** (inspired by `arXiv:2605.15156`): SFT/LoRA a small 1.5B–3B model on the script catalog + synthetic QA + `events` logs (with continual updates via TIES/DARE model merging). Validate any returned script IDs against SQLite, and benchmark head-to-head against Phase 3's hybrid RAG on `evals/retrieval.jsonl` and `evals/tokens.py`.
- Ship only if Recall@3 on the held-out set improves by ≥ 3 points over the base model.

---

## 17. Phases, tasks and acceptance checks

Time budget from your tracker: **8–10 h/week**. Estimates assume Antigravity writes the code and you review and test.

### Phase 0: Setup (≈ 2 h)
- [x] `git init`, `.gitignore` (Python, `.venv`, `evals/results/*.tmp`).
- [x] `uv init --package scripts-mcp`, `src/` layout, Python ≥ 3.11, add deps from §4 (not ollama/fastapi yet).
- [x] `AGENTS.md` for this repo: "Read PLAN.md. Work only on the current phase. Run `uv run pytest` and `uv run ruff check` before finishing. Do not change §2 decisions."
- [x] Spike: sqlite-vec loads on this machine; fastembed downloads `bge-small` and embeds one sentence. Record the result in this file.
- **Done when:** `uv run scripts-mcp --help` works; spike passes.
- **Phase 0 spike result (2026-11-26):** Passed on Windows Python 3.12.11 (`.python-version` pinned to `3.12`), SQLite 3.49.1, `sqlite-vec v0.1.9` (`enable_load_extension(True)` + `sqlite_vec.load(conn)` works; verified `SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k = 1`). `fastembed==0.9.1`: `BAAI/bge-small-en-v1.5` (384 dims, 16.4 ms for 2 sentences after load), `TextCrossEncoder` (imported from `fastembed.rerank.cross_encoder`) supports both `Xenova/ms-marco-MiniLM-L-6-v2` (9.5 ms for 2 pairs; emits raw logits like `-11.20`, confirming sigmoid normalization is required) and `BAAI/bge-reranker-base`.

### Phase 1: Store + MCP server + capture (≈ 10–12 h)
Learning: MCP, tool calling, Advanced Python (dataclasses/pydantic, packaging with uv, typed + tested), harness engineering.
- [x] `config.py`, `models.py`, `db.py` (schema §7, without the vec table yet), `store.py`, `secrets.py`.
- [x] `ingest.py` with exact-hash dedupe only.
- [x] Temporary search = FTS5 BM25 only (Phase 2 replaces it).
- [x] `server.py` with all six tools (§8), compact replies, events logged.
- [x] `hooks.py` + `scripts-mcp hook ...` commands (§12.3).
- [x] `scripts-mcp ingest <folder>` to bulk-load scripts; `scripts-mcp search "<q>"` for manual testing.
- [x] 30+ fixture scripts in `tests/fixtures/scripts/`: Excel, Word (python-docx), PDF merge, CSV clean, bulk rename, HTTP with retry, ADB screenshot pull, git branch cleanup, PowerShell disk report, image resize, JSON↔CSV, etc. Realistic code, 30–200 lines each.
- [x] Integration snippets in `integrations/` (§12).
- **Tests:** save → find → copy → report round trip; secret rejection; duplicate detection; `copy_script` refuses to overwrite; hook `pre-write` deny/allow cases and fail-open on bad stdin; FTS query with special characters (`"`, `*`, `-`, `:`) does not crash. (18/18 passing)
- **Done when:** registered in Claude Code and Antigravity, a real session asks for "make an Excel report" → agent calls `find_script` → `copy_script` → edits → runs → `report`. Recorded in `evals/results/phase1-demo.md` (programmatic MCP round-trip verified; global user MCP registration left to owner).

### Phase 2: Real search: chunking, embeddings, hybrid, reranking (≈ 10–12 h)
Learning: chunking strategies + overlap, embeddings, retrieval, reranking, RAG; asyncio / `run_in_executor` for embedding off the event loop.
- [x] `chunking.py` (§11), with tests per language (py, ps1, js) and the fallback.
- [x] `embed.py` lazy models; `chunks_vec` table; `scripts-mcp reindex`; `scripts-mcp rebuild-index` (from `meta.json` mirrors, §18).
- [x] `search.py`: BM25 + vector + RRF + rerank + boosts + `MIN_SCORE`.
- [x] Near-duplicate + semantic dedupe in `dedupe.py`.
- [x] Model work runs in a thread (`asyncio.to_thread` / executor) so MCP calls never block.
- **Tests:** RRF maths on a hand-made example; a query with no keyword overlap still finds the right script; reindex after a model change; latency on 1,000 synthetic scripts. (29/29 passing; 1,000-script warm p95 < 400 ms verified)
- **Done when:** manual queries clearly beat BM25-only on 10 hand-picked cases.

### Phase 3: Evals (≈ 6–8 h)
Learning: evals, measuring hallucination/grounding, experiment design.
- [x] `evals/retrieval.jsonl` (≥ 60 lines incl. 10 no-match). *(68 queries: 56 matched + 12 no-match)*
- [x] `scripts-mcp eval retrieval --configs all` → markdown table.
- [x] `scripts-mcp eval tokens --transcripts <dir>` → token table (§14.2).
- [x] Tune `MIN_SCORE`, dedupe thresholds, embedding model choice. Write the final values into this file. *(`MIN_SCORE = 0.08`, `RERANK_CANDIDATES = 6`, `query_prefix = ""` → `hybrid+rerank`: Recall@1=0.964, Recall@3=0.964, MRR=0.964, No-Match Acc=1.000, p95=378.3 ms in `evals/results/2026-11-26-retrieval.md`)*
- **Done when:** v1 targets in §14 are met, or the gap is written down with the next fix. *(All §14.1 v1 targets met; live Claude Code token eval `tokens.py` parser tested, live session comparison left to owner.)*

### Phase 4: Curator (≈ 10–12 h)
Learning: SLMs, quantisation, structured output / JSON mode, agents, DSA (MinHash/LSH, union-find clustering).
- [ ] Install Ollama, pull the model (`ollama pull qwen2.5-coder:7b`). *(Ollama not installed yet; `ollama` Python client installed and tested with mocks.)*
- [x] `curator/` steps 1–8 (§13), each runnable with `--step`.
- [x] `scripts-mcp curate --dry-run` prints what would change.
- [x] Task Scheduler entry (an `install-schedule` CLI command that calls `schtasks /Create ...`, plus `uninstall-schedule`).
- **Tests:** model calls mocked; invalid JSON retry path; proposals never touch trusted versions; lock file prevents two runs. (37/37 passing)
- **Done when:** a week of nightly runs with clean reports, and at least one accepted generalisation (a hard-coded value turned into a parameter). *(Live Ollama week-long run pending Ollama installation.)*

### Phase 5: Windows app (≈ 15–20 h)
Learning: FastAPI services, async, UI design system.
- [x] Screens §15, in order: Library → Detail → Inbox → Proposals → Stats → Settings. *(Implemented in `app/backend.py`, `app/main.py`, `app/static/`, and `scripts-mcp ui`; tested via FastAPI `TestClient`.)*
- **Done when:** you can run a full day without touching the database or the folders by hand.

### Phase 6: Fine-tuning (optional, ≈ 8–10 h)
Learning: fine-tuning, LoRA, evals with held-out data. See §16.

---

## 18. Risks and how the plan handles them

| Risk | Handling |
|---|---|
| Agents ignore the server | Rules text in every agent + Claude Code `pre-write` hook. Measure the hit rate in Stats. |
| Weak matches waste tokens | `MIN_SCORE` cut-off, tuned in Phase 3; replies carry no code by default. |
| Library fills with junk | `inbox` status, curator dedupe/merge, `broken`/`deprecated` states, 180-day stale flag. |
| Secrets leak into the library | Secret scan on every save and on inbox ingest; values never logged. |
| Unsafe code runs | Server never runs scripts; curator only compiles, lints and runs `--help` with a timeout in a temp folder. |
| SQLite corruption | Data outside OneDrive; nightly backups; `meta.json` mirrors let you rebuild with `scripts-mcp rebuild-index`. |
| Model swap breaks vectors | `meta.embed_model` check at start + `reindex` command. |
| Hook slows or breaks Claude Code | Import-light hooks, < 300 ms, fail open, `SCRIPTS_MCP_HOOKS=off`. |
| Tool definitions cost tokens in every session | Six short tools, docstrings ≤ 400 tokens in total. |
| Windows paths with spaces (this OneDrive path) | Always quote; use `pathlib`; test with a path containing spaces. |

---

## 19. How to run this with Antigravity

One phase = one Antigravity task (split Phase 1 into 1a "store + ingest + secrets", 1b "MCP server", 1c "hooks + integrations" if a task gets too long).

Brief template for each task:
```
Read PLAN.md fully. Implement Phase <N> only (section 17), following sections <list> exactly.
Do not change the decisions in section 2. Work on branch agy/phase-<N>.
Before finishing: `uv run ruff check`, `uv run mypy src`, `uv run pytest` must pass.
Report: files changed, tests added, anything in PLAN.md that was unclear or that you had to decide.
```

After each phase (you, or Claude as reviewer):
1. Read the diff; check it against the phase's "Done when" line.
2. Run the tests yourself.
3. Run the phase's manual demo.
4. Update this file: tick the boxes, record tuned values and any new decisions.
5. Merge, then start the next phase.

---

## 20. Roadmap topics covered

| Track / topic | Phase |
|---|---|
| Python: dataclasses, pydantic, typing, testing, packaging with uv | 0–1 |
| Python: async, `run_in_executor`, semaphores (rate-limit model calls) | 2, 4 |
| Python: decorators (retry with backoff for Ollama calls) | 4 |
| FastAPI services | 5 |
| MCP, tool calling | 1 |
| Harness engineering, agents | 1, 4 |
| Chunking strategies and overlap | 2 |
| Embeddings, retrieval, RAG | 2 |
| Reranking | 2 |
| Evals | 3 |
| Hallucination / grounding | 3 |
| SLM, quantisation | 4 |
| Fine-tuning, LoRA | 6 |
| DSA: hashing, MinHash/LSH, union-find, graph clustering | 2, 4 |
| Foundations: processes, subprocess, timeouts, localhost security | 4, 5 |
