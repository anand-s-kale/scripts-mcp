"""Script search (Phase 1: FTS5 BM25; upgraded in Phase 2 to hybrid + rerank)."""

from __future__ import annotations

import json
import sqlite3

from scripts_mcp.config import TRUST_MULTIPLIER, Config
from scripts_mcp.db import escape_fts_query, log_event
from scripts_mcp.models import FindResponse, SearchHit


def find_scripts(
    conn: sqlite3.Connection,
    config: Config,
    task: str,
    *,
    language: str | None = None,
    collection: str | None = None,
    top_k: int = 3,
    include_inbox: bool = False,
) -> FindResponse:
    """Search the script library for scripts matching task."""
    fts_query = escape_fts_query(task)
    if not fts_query:
        log_event(conn, "find", agent=config.agent, query=task, payload={"hits": []})
        conn.commit()
        return FindResponse(
            hits=[],
            hint="No searchable terms in query. Write a new script, then call save_script.",
        )

    allowed_trust = ("trusted", "inbox") if include_inbox else ("trusted",)
    placeholders = ",".join("?" for _ in allowed_trust)

    clauses = [f"s.trust IN ({placeholders})"]
    params: list[object] = [fts_query, *allowed_trust]

    if language:
        clauses.append("s.language = ?")
        params.append(language)
    if collection:
        clauses.append("s.collection = ?")
        params.append(collection)

    where_sql = " AND ".join(clauses)
    sql = f"""
        WITH fts_hits AS (
            SELECT
                c.script_id,
                bm25(chunks_fts) AS raw_bm25
            FROM chunks_fts
            JOIN chunks c ON c.chunk_id = chunks_fts.rowid
            WHERE chunks_fts MATCH ?
            ORDER BY raw_bm25 ASC
            LIMIT 60
        )
        SELECT
            s.*,
            v.lines AS current_lines,
            MIN(f.raw_bm25) AS raw_bm25
        FROM fts_hits f
        JOIN scripts s ON s.id = f.script_id
        JOIN versions v ON v.script_id = s.id AND v.ver = s.current_ver
        WHERE {where_sql}
        GROUP BY s.id
        ORDER BY raw_bm25 ASC
        LIMIT 30
    """
    rows = conn.execute(sql, params).fetchall()

    hits: list[SearchHit] = []
    for r in rows:
        # FTS5 bm25() returns negative values where more negative is better.
        raw_bm25 = float(r["raw_bm25"])
        base_score = 1.0 / (1.0 + max(0.0, 1.0 / (1.0 + abs(raw_bm25))))
        if raw_bm25 < 0:
            base_score = min(0.99, abs(raw_bm25) / (abs(raw_bm25) + 2.0))
        trust = str(r["trust"])
        score = round(base_score * TRUST_MULTIPLIER.get(trust, 1.0), 4)

        successes = int(r["successes"])
        failures = int(r["failures"])
        total = successes + failures
        success_rate = round(successes / total, 2) if total > 0 else 0.0

        params_raw = json.loads(r["params_json"]) if r["params_json"] else []
        deps_raw = json.loads(r["deps_json"]) if r["deps_json"] else []
        hits.append(
            SearchHit(
                id=str(r["id"]),
                title=str(r["title"]),
                language=str(r["language"]),
                description=str(r["description"])[:300],
                usage=r["usage"],
                params=[str(p.get("name", "")) for p in params_raw if isinstance(p, dict)],
                deps=[
                    f"{d.get('name', '')}{d.get('version') or ''}"
                    for d in deps_raw
                    if isinstance(d, dict)
                ],
                trust=r["trust"],
                success_rate=success_rate,
                score=score,
                lines=int(r["current_lines"]),
            )
        )

    hits.sort(key=lambda h: h.score, reverse=True)
    top_hits = hits[:top_k]

    log_event(
        conn,
        "find",
        agent=config.agent,
        query=task,
        payload={"hits": [h.id for h in top_hits]},
    )
    conn.commit()

    if not top_hits:
        return FindResponse(
            hits=[],
            hint="No good match. Write a new script, then call save_script.",
        )

    return FindResponse(
        hits=top_hits,
        hint="Use copy_script(id, dest_dir) then edit; do not retype the code.",
    )
