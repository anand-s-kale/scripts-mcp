---
name: scripts-curate
description: Curate ScriptsMCP inbox, uncategorised scripts, and CLI generalisation proposals using the connected AI agent's own intelligence (no local LLM required).
---

# /scripts-curate

Curate pending ScriptsMCP items using your own reasoning (Graphify-style Agent-First curation), without needing Ollama or any local model.

## Steps

1. Call `curate_pending(max_items=10)` on the `scripts` MCP server (or run `scripts-mcp curate --export-tasks -`).
   - Secret-bearing inbox scripts are automatically quarantined to `inbox/_rejected/`.
   - Replies return compact file `path`s instead of raw code; read only the files you need.
2. If `inbox`, `uncategorised`, and `generalise` are all empty, report "Nothing to curate" and stop.
3. For each item (dispatch parallel subagents if there are many items):
   - **Inbox:** Pick the best `collection` from `taxonomy`, write a concise `title`, `description` (<=300 chars), `usage`, `params`, `tags`, `3-5` natural-language `synthetic_queries` (for paraphrased retrieval), and key `entities` (libraries/APIs).
   - **Uncategorised:** Pick the best `collection` from `taxonomy` (or set `new_collection_proposal` if none fits).
   - **Generalise:** Only unreviewed trusted scripts (`generalise_reviewed_ver < current_ver`) are listed. If a script hardcodes paths, URLs, or names, refactor them into CLI flags with the original values as defaults (`changed: true`, full `code`, one-line `summary`).
4. Call `apply_curation(results_json=...)` with JSON matching `expected_schema` from step 1.
   - `apply_curation` records `generalise_reviewed_ver` and always writes proposals (`proposals/gen-...`) for owner review; it never auto-executes or auto-accepts generalisations.
5. Report how many scripts were ingested, grouped, auto-generalised, or saved as proposals.
