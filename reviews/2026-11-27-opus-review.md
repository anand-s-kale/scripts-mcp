# ScriptsMCP review: branch `agy/agent-first-intelligence` and whole product

- **Reviewer:** Claude Opus 5.5 (Claude Code), 2026-11-27
- **Branch:** `agy/agent-first-intelligence` @ `33c1e62` (local and `origin` match), 2 commits on top of `main` @ `ab439db`
  - `c6fe469` feat: Graphify-style agent-first intelligence with optional local ML extras
  - `33c1e62` fix(tests): cross-platform scripts-mcp binary name in test_hooks
- **Diff:** 29 files, +1325 / −176
- **Audience:** the agent that will make the fixes and then merge. Read section 0 first.

---

## 0. Verdict and instructions for the fixing agent

**Verdict: do not merge yet.** The idea behind the branch is good: zero model downloads by default, with the connected agent doing the semantic work. All checks are green. But the branch adds one data-loss bug, makes the default search mode worse at saying "no match", and breaks the upgrade path for an existing library. Fix the **Must fix** items (B1–B5), then merge.

### Working rules (from `AGENTS.md`)
- Work on `agy/agent-first-intelligence` (or a branch cut from it). Do not push to `main` until the merge step below.
- Read `PLAN.md` before changing anything. The branch's changes to section 2 (D3, D4, D5, D10) are approved by the owner; see B9.
- Never write test data into `%USERPROFILE%\.scripts-mcp\`. Use `tmp_path` and `SCRIPTS_MCP_HOME`.
- Before finishing, all of these must pass:
  ```powershell
  uv run ruff check
  uv run mypy src
  uv run pytest
  uv run --all-extras mypy src app
  uv run --all-extras pytest
  ```
  The plain `uv run pytest` skips 3 tests (desktop app plus 2 hybrid search tests), so the `--all-extras` run is required too.

### Merge procedure (only after every Must-fix item has a fix **and** a regression test)
1. Run the five commands above. All must pass.
2. Re-run the retrieval eval and save the report: `uv run --all-extras scripts-mcp eval retrieval --configs all --output evals/results/<date>-retrieval.md`. Check that the `agent` row has No-Match Acc ≥ 0.80 (see B3).
3. Update `PLAN.md` (tick boxes, write in the decisions changed by this branch) and the README eval table.
4. Merge with `git checkout main`, then `git merge --no-ff agy/agent-first-intelligence`, then run the five commands again on `main`, then `git push origin main`. This repo's history uses `--no-ff` merges.
5. If any Must-fix item can't be fixed, **do not merge**. Write down what is blocked and stop.

---

## 1. How this review was checked

| Check | Result |
|---|---|
| `uv run ruff check` | pass |
| `uv run mypy src` | pass (25 files) |
| `uv run --all-extras mypy src app` | pass (28 files) |
| `uv run pytest` (core install) | 39 passed, **3 skipped** (`fastapi` missing; 2 × needs `[local-embeddings]`) |
| `uv run --all-extras pytest` | 42 passed |
| Retrieval eval, `agent` + `bm25` (core install) | `agent`: R@1 0.946, R@3 0.982, MRR 0.961, **No-Match Acc 0.000**, p95 1.0 ms |
| Bug reproductions | Run against copies in a temp folder. The real `~/.scripts-mcp` was not modified. |

---

## 2. Branch review: `agy/agent-first-intelligence`

### What the branch does
- New default search mode `agent`: FTS5 BM25 plus a compact `catalog` (id, language, title, tags) that the calling agent can choose from when BM25 returns fewer than `top_k` hits.
- `fastembed` and `sqlite-vec` move to the `[local-embeddings]` extra; `ollama` moves to `[ollama]`. The DB, ingest, dedupe and search code now skips vectors when they are missing.
- `synthetic_queries` and `entities` added to `save_script` and stored as a `synthetic_query` chunk.
- New MCP tools `curate_pending` and `apply_curation`, a `/scripts-curate` skill, and `curate --export-tasks / --apply-tasks` on the CLI.
- Curator backend `auto` now picks a headless agent CLI (`claude` → `agy` → `codex` → `gemini`), then Ollama, then none.

### What is good
- Optional imports are handled cleanly: clear `RuntimeError` messages that say which extra to install, and `has_fastembed()` / `has_sqlite_vec()` checks.
- `extract_json_payload` handles the Claude `--output-format json` envelope, markdown fences and extra prose. It is tested.
- Curation results are validated with pydantic, and every error is collected in a list instead of stopping the whole run.
- Core install footprint and search latency drop a lot (p95 about 1 ms in core mode).

### Must fix before merge

#### B1. `apply_curation` can delete any folder on disk (critical, confirmed)
`src/scripts_mcp/curator/tasks.py:169` builds `item_dir = config.inbox_dir / str(item_id)` from caller-supplied JSON keys. Line 208/210 then runs `shutil.rmtree(item_dir)`. With pathlib, an absolute key replaces the whole path, and `..` segments walk out of the inbox. This is now reachable from **any MCP client** through the `apply_curation` tool, so a prompt injection or a confused agent is enough.

- **Repro (done):** `apply_curation_results(conn, cfg, {"inbox": {"<abs path of a folder holding a .py file>": {...valid describe...}}})` ingested the file and then **deleted the whole folder** (`victim dir still exists: False`).
- Same kind of bug at `tasks.py:228`: `proposals_dir / f"new-col-{decision.new_collection_proposal}"` uses the collection name the agent sent, which can contain `../`. That path was copied from `curator/group.py:85`, where it is an existing bug, but it can now be reached over MCP.
- **Fix:** add one helper, for example `safe_child(base: Path, name: str) -> Path`, that rejects names with `/`, `\`, `:`, a leading `.` or `..`, or an absolute path, and checks `resolved.is_relative_to(base.resolve())`. Use it for every caller-supplied id: inbox `item_id`, `new_collection_proposal` (also run `slugify()` on it), and `sid` keys. Use the same helper in `app/backend.py` (see P1).
- **Tests:** an absolute path, `..`, `..\\x` and `a/b` are each rejected with an error entry, and nothing outside `inbox_dir` / `proposals_dir` is touched.

#### B2. An existing library breaks after a core-only install (high, confirmed)
Every library built from `main` already has a `chunks_vec` table (vec0). Plain `uv sync` now **removes** `sqlite-vec` and `fastembed` from the venv, because uv syncs exactly. `has_vec_table()` (`db.py:143`) only checks `sqlite_master`, so it returns `True` even though the vec0 module is not loaded. Then:
- **Repro (done, on a copy of the real `index.db`):** `reindex_library()` → `OperationalError: no such module: vec0`.
- Any code path that deletes or reads existing vectors fails the same way: `replace_chunks` for a script that already has chunks (new versions through `based_on`, reindex, rebuild-index), `find_semantic_duplicate`, and `find_duplicate_groups`.
- **Fix:** make `has_vec_table()` mean "exists **and** usable". For example, run `conn.execute("SELECT 1 FROM chunks_vec LIMIT 0")` inside `try/except sqlite3.OperationalError: return False`, or track whether `sqlite_vec.load()` ran on this connection. Keep the table (don't drop vectors the user may want back). Just skip it.
- **Tests:** build a DB with sqlite-vec, then reopen it with `connect(..., load_vec=False)` and run reindex, new-version save and curator dedupe. None of them may raise. Also add an upgrade note to the README: "after upgrading, use `uv sync --extra local-embeddings` to keep hybrid search".

#### B3. The default `agent` mode never says "no match" (high, confirmed)
In `agent` and `bm25` modes, `search.py:315` normalises scores to the best candidate (`score / max_rrf`), so the top hit always scores about 1.0. `search.py:362` then returns `scored_hits[:top_k]` with **no `MIN_SCORE` cut**. BM25 matches almost any word, so:
- No-match accuracy in the default mode is **0.000** (the PLAN §14 target is ≥ 0.80; the old default `hybrid+rerank` scored 1.000).
- Examples on the fixture library: `"translate this text to french"` → `csv-data/json-csv-convert`, `http-api/smtp-notify-env`, `word/fill-template`, with the hint "Use copy_script… do not retype". `"the"` → 3 hits.
- So the `catalog` fallback, the main feature of this branch, almost **never fires**: every probe above returned `catalog=0`. This also breaks the PLAN §8.1 rule that weak matches cost more tokens than they save.
- **Fix (pick one, measure it with the eval):**
  1. Use the raw FTS5 `bm25()` value (or query-term coverage: the share of non-stopword query terms found in the hit) as an absolute confidence. Drop hits below a calibrated floor (`SCRIPTS_MCP_AGENT_MIN_SCORE`). When the floor removes hits, return the catalog instead.
  2. Or: when the top hit is weak, return the top hits **marked low-confidence** together with the catalog, and change the hint to "verify before copying".
- Add the `agent` row to `evals/results/` and the README table. Target: No-Match Acc ≥ 0.80 with R@3 ≥ 0.90.
- **Tests:** add the 12 no-match queries from `evals/retrieval.jsonl` as a test in agent mode (most must return `hits=[]` with a non-empty catalog).

#### B4. `apply_curation` auto-accepts and runs code sent by the caller (high, security)
`tasks.py:287`: for `generalise` entries, code sent through MCP is written to a temp folder and **executed** (`python script.py --help`, plus `pytest` on the existing test). If that passes, it is saved as a **new current version of a trusted script, which stays `trusted`** (`ingest.py:248-282` keeps `parent_meta.trust`). PLAN §13 allowed auto-accept when the code came from the local curator model. Through MCP, the code now comes from any connected agent, including one that just read prompt-injected content. One `apply_curation` call can swap a trusted script that every agent is then told to copy and run.
- **Fix:** on the MCP and `--apply-tasks` path, **never auto-accept**. Always write a proposal (`proposals/gen-…`) for the user to accept in the desktop app. Keep auto-accept only for the in-process scheduled curator, if at all. Don't execute caller code during `apply_curation`. Defer the validation to proposal-accept time, or run it only for the scheduled curator.
- Related: the headless curator backends (`llm.py:124`) send raw inbox code (untrusted) to `claude -p`, `codex exec` or `agy -p` with default tool permissions. Run them with tools turned off or a read-only sandbox (check each CLI's current flag, for example Claude Code's tool allow/deny options or Codex's read-only sandbox). The curator only needs text in and JSON out.
- **Tests:** `apply_curation` with a `generalise` entry never changes `current_ver` and never runs a subprocess (mock `subprocess.run` and assert it isn't called). It creates a proposal folder.

#### B5. The default curator backend can't start on Windows (high, confirmed on this machine)
`detect_available_backend()` (`llm.py:159`) uses `shutil.which("claude")`, which finds `…\npm\claude.CMD`. `raw_json_chat()` then calls `subprocess.run(["claude", …])` (`llm.py:143`), and `CreateProcess` does **not** resolve `.cmd` shims: `FileNotFoundError [WinError 2]`. So on this machine `scripts-mcp curate` with `--backend auto` fails on every item. `codex` and `gemini` are usually npm shims too.
- **Fix:** resolve once with `exe = shutil.which(name)` and run `[exe, …]`. `.cmd`/`.bat` files run through `cmd.exe`, so check how arguments are quoted. Prefer sending the prompt on **stdin** for every backend, including `agy`, where the full prompt with up to 6000 characters of code is currently passed in argv. Fail over to the next available backend when one can't start.
- **Tests:** mock `shutil.which` to return `X:\\npm\\claude.CMD` and assert that `subprocess.run` receives that full path. Also test a backend that can't start falling back to the next one.

### Should fix (can be in the same PR, or a follow-up issue before more features)

#### B6. `synthetic_queries` are lost on reindex, rebuild and new versions (medium)
They exist only as a chunk row. `reindex_library` (`ingest.py:492`), `rebuild_index_from_disk` (`ingest.py:527`) and every `based_on` new version (`ingest.py:284`) rebuild chunks with `chunk_script()` alone, so the agent-written phrasings disappear. That includes the generalise auto-accept path. **Fix:** add `synthetic_queries` and `entities` to `ScriptMeta` so they are saved in `meta.json` (which survives DB loss), and have one function that builds all chunks for a script, including the synthetic one, used everywhere.

#### B7. `curate_pending` replies are large and repeat the same work (medium, token cost)
Every call returns up to 10 inbox items **and** the 10 most-used trusted scripts with up to 6000 characters of code each (`tasks.py:70`, `tasks.py:89-116`). That is about 120k characters, roughly 30k input tokens. Nothing records which scripts were already reviewed for generalisation, so the same 10 come back every time and their `gen-<slug>` proposals get overwritten. This goes against D6 (compact replies). **Fix:** return `path` instead of `code`, since the agent can read the file only when needed. Store a `generalise_reviewed_ver` per script and skip scripts already reviewed at their current version. Cap the reply size.

#### B8. Smaller things on the branch
- `curate_pending` / `--export-tasks` has a side effect: it moves inbox items that contain secrets into `_rejected/`. Either say so in the tool docstring or move that step into `apply_curation` / the curator.
- `CuratorLLM.__init__` now defaults to `qwen2.5-coder:7b`. Harmless, but `create_curator_llm` is the only place that should pick models.
- `server.py`: every tool call runs `init_schema()` (an `executescript` of the full schema). Do it once at startup.

#### B9. PLAN §2 decision changes: approved by the owner on 2026-11-27 (resolved)
The branch rewrites **D3, D4, D5 and D10**. The owner approved these changes on 2026-11-27, and an approval note is now in PLAN.md §2 (uncommitted, in the working tree; commit it with your fixes). Do not revert these decisions. Still fix the leftovers: the §3 diagram still says "Ollama local model", §11 still says `MIN_SCORE=0.08` as if it applied to the default mode, and the README "Development" section says `mypy src app` while `AGENTS.md` says `mypy src`. Pick one, preferably `src app`.

#### B10. Test gaps added by this branch
`tests/test_agent_first.py` has 4 tests, all happy paths. Missing: path validation for `apply_curation` (B1), the upgrade scenario (B2), agent-mode no-match (B3), "no auto-accept over MCP" (B4), Windows `.cmd` resolution (B5), and synthetic queries surviving a reindex (B6). Also make CI or the pre-merge checklist run `--all-extras`. Otherwise the desktop app is never tested by default.

---

## 3. Whole-product review

### What the product is
A local MCP server (`scripts`) plus a library at `~/.scripts-mcp`. Agents search it before writing a script, copy a working script to disk instead of retyping it, and report whether it worked. It also has Claude Code hooks (enforce search, capture new scripts), a curator (describe, group, dedupe, generalise, smoke tests), retrieval and token evals, and a localhost desktop app. About 4,500 lines of Python in `src/` and `app/`, plus 42 tests.

### Overall assessment
**Engineering quality: good. Product value: still unproven.** The design is disciplined: a single-source-of-truth PLAN, recorded decisions, a token-first API (no code in replies, copying on disk), immutable versions with `meta.json` mirrors, secret scanning on every save, hooks that fail open, tool work moved off the event loop, typed and lint-clean code. It is better structured than most personal projects at this stage.

The weak spots are (a) **trust boundaries**: too many paths let any agent change what counts as "trusted", or delete files by id; and (b) **evidence**: the main claim (≥ 50% fewer output tokens) has never been measured.

### Strengths
1. **The token-saving design is right.** `find_script` sends metadata only, `copy_script` copies on disk, `get_script(include_code=False)` by default, and replies are compact JSON. `test_server.py` checks the token budget.
2. **Safety basics are in place.** Secret scan using `detect-secrets` plus regexes, with values never returned. `copy_script` refuses to write into the library and never overwrites without asking. The desktop app binds to 127.0.0.1 and needs a per-launch token, compared with `compare_digest`.
3. **Data durability.** The data lives outside OneDrive, there are backups, versions are never overwritten, and the index can be rebuilt from `meta.json` mirrors.
4. **Evals exist** (68 queries, including 12 no-match) and have actually been used to tune `MIN_SCORE` and `RERANK_CANDIDATES`.
5. **Hooks are import-light and fail open**, with a kill switch (`SCRIPTS_MCP_HOOKS=off`).

### Product-level issues (most were already on `main` before this branch)

#### P1. The desktop app's inbox and proposal endpoints can delete the whole library (critical, already on main, confirmed)
`app/backend.py:296`: `item_dir = cfg.inbox_dir / item_id`, then `rmtree`. `POST /api/inbox/%2E%2E/reject` (with a valid token) returned `200 {"ok":true,"rejected":".."}` and **deleted the entire data folder**: `index.db`, `library/` and `backups/` (tested on a temp `SCRIPTS_MCP_HOME`). The same pattern appears at `backend.py:260` (approve) and in `curator/run.py:184,232` (`accept_proposal` / `reject_proposal` with `proposal_id`). **Fix:** the same `safe_child` helper as B1. Also keep `backups/` outside anything the app can `rmtree`.

#### P2. The desktop app is open to DNS rebinding (medium, already on main)
`GET /` (`backend.py:66`) returns the HTML with the session token in it and doesn't check the `Host` header. A web page whose domain is rebound to 127.0.0.1 can read `/`, take the token, and call every API, including the delete paths in P1. **Fix:** add `TrustedHostMiddleware(allowed_hosts=["127.0.0.1", "localhost"])`, and pass the token in the pywebview URL fragment or JS bridge instead of the HTML body.

#### P3. Any agent can replace a trusted script (high, already on main)
The public `save_script` MCP tool accepts `based_on=<any id>`. It makes a **new current version and keeps the parent's trust** (`ingest.py:248-282`). Every agent is then pointed at the new code as `trusted`. One `report(worked=true)` from any agent also promotes `inbox` → `trusted`. **Fix:** a `based_on` version should start as a candidate. Either keep the previous version current until the new one gets `report(worked=true)`, or set the script back to `inbox`. Show "new version pending" in the app.

#### P4. Regrouping changes the collection but not the id or files, and rebuild undoes it (medium, already on main)
`group.py:106-109` (and now `tasks.py:248-251`) set `meta.collection` and write a new `meta.json` under `library/<new-collection>/<slug>/`. The id stays `uncategorised/<slug>`, the version files stay in the old folder, and the old `meta.json` stays there too. `rebuild_index_from_disk` reads `sorted(glob("*/*/meta.json"))` (`ingest.py:519`), so `uncategorised/...` is read **last** and puts the old collection back. PLAN §6 says "a move is a new ID plus an alias row". **Fix:** either do a real move (new id, move the folder, add an alias row, delete the old mirror), or keep the mirror path fixed by id and treat `collection` as a label only. Then update PLAN §6.

#### P5. The value claim has never been measured (product risk)
PLAN §14.2 (token eval with 10 live tasks, with and without the server) is marked "parser tested, live comparison left to owner". Phase 4's "week of nightly runs, ≥ 1 accepted generalisation" is not done. Phase 1's "real session" demo is programmatic only. Until the token eval runs, nobody knows if the product saves tokens in practice. Agents also pay a fixed cost for 8 tool definitions in every session. **Recommendation:** pause new features and run §14.2 next. It is a one-afternoon job and decides whether the curator and app work is worth it.

#### P6. Search scores aren't comparable across queries
Outside `hybrid+rerank`, `score` is relative to the best candidate, so the top hit is always about 1.0 plus boosts. Agents and the Stats screen will read it as confidence. This is fixed together with B3.

#### P7. Enforcement only covers one route
The `pre-write` hook only catches the `Write` tool creating a new script file. `Bash` heredocs (`cat > x.py`), `Edit` on an empty file, and every non-Claude agent bypass it. That is fine for v1, but the Stats "hit rate" will look better than it is. Consider adding `Bash` commands that create script files to `track-file`, so at least the capture rate is accurate.

#### P8. Small items
- `estimated_output_tokens_saved = copies * 1350` (`backend.py:366`) is a fixed guess. Label it "estimate" in the UI until P5 gives a measured number.
- `mcp>=2.3.0` with `mcp.server.mcpserver.MCPServer`. Pin an upper bound (`<3`), because the SDK module layout has changed between majors.
- The generalise validator runs `sys.executable -m ruff`, but ruff is only a dev dependency. In a `uv tool install` it always fails, which is safe (everything becomes a proposal). Better: say why in the proposal, or treat "ruff not installed" as "skip lint".

---

## 4. Summary table for the fixing agent

| ID | Severity | Where | Introduced by branch? | Must fix before merge? |
|---|---|---|---|---|
| B1 | Critical | `curator/tasks.py:169,208,210,228` | Yes (MCP exposure) | **Yes** |
| B2 | High | `db.py:143` + callers | Yes | **Yes** |
| B3 | High | `search.py:315,362` | Yes (new default) | **Yes** |
| B4 | High | `curator/tasks.py:287`, `curator/llm.py:124` | Yes | **Yes** |
| B5 | High | `curator/llm.py:143,159` | Yes | **Yes** |
| P1 | Critical | `app/backend.py:260,296`, `curator/run.py:184,232` | No (on main) | **Yes**: same helper as B1, trivial to include |
| B6 | Medium | `ingest.py:284,492,527` | Yes | Should |
| B7 | Medium | `curator/tasks.py:70,89-116` | Yes | Should |
| B9 | Process | `PLAN.md` §2 | Yes | Approved 2026-11-27; only fix doc leftovers |
| B10 | Medium | `tests/` | Yes | With B1–B5 |
| P3 | High | `ingest.py:248-282`, `store.py` report | No | Follow-up PR |
| P2 | Medium | `app/backend.py:66` | No | Follow-up PR |
| P4 | Medium | `curator/group.py:106`, `tasks.py:248`, `ingest.py:519` | No | Follow-up PR |
| P5 | Product | PLAN §14.2 | No | Next milestone |
| B8, P6–P8 | Low | various | Mixed | Optional |

**Merge rule:** merge to `main` only when B1–B5 and P1 are fixed with regression tests, the five check commands pass, and the `agent` eval row meets No-Match Acc ≥ 0.80 (or the owner explicitly accepts a lower number written into PLAN.md).

---

## 5. Verification of the merged fixes (Opus, 2026-11-27, on `main` @ `a7c5f45`, Windows)

The original reproductions were re-run against `main`, on scratch copies only.

| Item | Result on `main` |
|---|---|
| B1 | **Fixed.** An absolute-path `item_id` gives `unsafe_path`, and the target folder is untouched. |
| P1 | **Fixed.** `POST /api/inbox/%2E%2E/reject` returns `400 Unsafe path component`, and the data folder survives. |
| B2 | **Fixed.** With `sqlite_vec` unavailable on a copy of the real library, `has_vec_table` is `False`; reindex (32 scripts) and a `based_on` new version both succeed. |
| B3 | **Fixed for accuracy.** "translate this text to french" and "the" now return `hits=[]`. Token cost regressed; see V2. |
| B4 | **Fixed.** `tasks.py` has no subprocess or validation call left. Generalisations are always proposals. |
| B5 | **Fixed for `claude`:** a real call through `…\npm\claude.CMD` returned `{"ok": true}`. **Broken for `agy`;** see V1. |
| Checks | ruff and mypy pass on core and all-extras; pytest passes (46). One run with `--all-extras` had **1 failure** that did not happen again in 2 reruns (V3). |

### Remaining issues (follow-up PR)

#### V1. The `agy` curator backend fails on every call (high when agy is selected; `auto` picks `claude` first on this machine)
- `agy -p` takes the prompt as **its own value**. The current command `[agy, "-p", "--output-format", …]` with the prompt on stdin fails with: `-p took "--output-format" as its prompt`. Checked: `agy -p -` does **not** read stdin either. My review's advice to "send the prompt on stdin for every backend" was wrong for agy. Put the prompt right after `-p` (`[exe, "-p", prompt, "--output-format", "json", …]`).
- agy's JSON envelope puts the answer in **`response`**, not `result`. `extract_json_payload` only unwraps `result`, so it would still fail validation after the argv fix. Handle both keys.
- `--disable-slash-commands` makes agy ignore `--mode plan` (agy prints this warning). Drop that flag, or drop `--mode plan` and rely on `--sandbox`.
- The unit test mocked `subprocess.run`, so it didn't catch this. Add a test that checks the argv order for agy and that `extract_json_payload` handles the `response` envelope. One real `agy` call costs about 28k input tokens, so the curator should batch items per call where it can.

#### V2. `find_script` replies are 4× larger than before (medium, token cost, goes against D6)
The catalog is attached whenever `len(hits) < top_k` (`search.py:438`). With the new floor that is nearly every call, **even when there is a good hit**. On the fixture library, `"excel report with bold headers"` returns 1 correct hit **plus 30 catalog entries**: about 5,000 characters (~1,250 tokens), compared with about 300 tokens before. This lands on every script search, in every session. Also, the catalog is ordered by `uses`, not by the query, so on a large library the 30 entries have little to do with the request.
- **Fix:** attach the catalog only when `hits == []`, lower the default `catalog_fallback_limit` to about 10–15, and filter or rank the catalog by query (for example by collection or language from the best BM25 chunk) instead of global `uses`. Add a token-budget test: a reply with at least one hit stays under about 400 tokens.

#### V3. One flaky test on Windows (low)
One `uv run --all-extras pytest` run on Windows showed `1 failed, 45 passed`. Two later full runs passed (46/46). It was probably a timing or latency test, and it may have been slowed by other work running at the same time. If it happens again, run `pytest -rf` to get its name and add a wider timing margin or mark it `slow`.

#### V4. `gemini --sandbox` needs Docker or Podman (low, unverified)
The Gemini CLI sandbox flag needs a container runtime. Without one, the gemini backend may fail on every call. The fallback chain covers it, but it should be logged clearly.

---

## 6. P2, P3, P4 fixed (Opus, 2026-11-27, branch `claude/review-p2-p4`)

| Item | Fix | Tests |
|---|---|---|
| P2 | `TrustedHostMiddleware` allows only `127.0.0.1`/`localhost`. `GET /` no longer embeds the token; the launcher opens `…/#token=<t>` (the fragment never reaches the server), and `app.js` moves the token to `sessionStorage` and strips it from the address bar. | `test_desktop_app_rejects_foreign_host_header` (3 hosts); `test_desktop_app_auth_and_all_six_screens` asserts the token is not in the HTML. |
| P3 | `save_script(based_on=<trusted id>)` stores the new version as **pending** (`meta.pending`, `status: "pending_version"`); current version, metadata and search chunks are unchanged. Only the owner promotes it (`promote_pending_version` / `reject_pending_version`, desktop app Script detail with a diff, or accepting a proposal). Untrusted parents and `promote=True` update directly. The scheduled curator's auto-accepted generalisations now also land as pending. No MCP tool can promote. | `tests/test_review_p3_p4.py` (find/get/copy keep serving v1; promote, reject, version numbering; survives rebuild); app approve/409 path in `test_app.py`. |
| P4 | Folder and `meta.json` are tied to the id (`store.script_home`); `collection` is a label. Regrouping no longer writes a second mirror, and a meta.json-only leftover from older code is removed on the next mirror write (never a folder that holds script files). `rebuild-index` keeps the newest mirror per id. | `tests/test_review_p3_p4.py` (regroup → rebuild keeps collection, 1 mirror; legacy mirror recovery and cleanup; slug collision safety). |

DB migration: new nullable column `scripts.pending_json` (added automatically by `init_schema`).
