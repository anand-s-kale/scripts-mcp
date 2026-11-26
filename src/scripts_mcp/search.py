"""Hybrid script search: BM25 + sqlite-vec + RRF + cross-encoder rerank."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Literal

from scripts_mcp.config import (
    RECENCY_BOOST,
    RERANK_CANDIDATES,
    RERANK_SIGMOID_SHIFT,
    RERANK_SIGMOID_TEMP,
    RRF_K,
    SUCCESS_BOOST,
    TRUST_MULTIPLIER,
    Config,
)
from scripts_mcp.db import escape_fts_query, log_event, serialize_f32
from scripts_mcp.embed import EmbeddingService, normalize_rerank_score
from scripts_mcp.models import FindResponse, SearchHit

SearchMode = Literal["bm25", "vector", "hybrid", "hybrid+rerank"]


def rrf_fuse(
    bm25_ranks: dict[int, int],
    vec_ranks: dict[int, int],
    k: int = RRF_K,
) -> dict[int, float]:
    """Compute Reciprocal Rank Fusion scores per chunk_id from 1-based rank maps."""
    scores: dict[int, float] = {}
    for cid, rank in bm25_ranks.items():
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    for cid, rank in vec_ranks.items():
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


def _recency_factor(updated_at: str) -> float:
    try:
        dt = datetime.fromisoformat(updated_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        age_days = max(0.0, (datetime.now(UTC) - dt).total_seconds() / 86400.0)
        return max(0.0, 1.0 - min(age_days, 180.0) / 180.0)
    except Exception:
        return 0.0


def _bm25_chunk_ranks(conn: sqlite3.Connection, query: str, limit: int = 30) -> dict[int, int]:
    fts_query = escape_fts_query(query)
    if not fts_query:
        return {}
    rows = conn.execute(
        """
        SELECT c.chunk_id, bm25(chunks_fts) AS rank_score
        FROM chunks_fts
        JOIN chunks c ON c.chunk_id = chunks_fts.rowid
        WHERE chunks_fts MATCH ?
        ORDER BY rank_score ASC
        LIMIT ?
        """,
        (fts_query, limit),
    ).fetchall()
    return {int(row["chunk_id"]): idx for idx, row in enumerate(rows, start=1)}


def _vector_chunk_ranks(
    conn: sqlite3.Connection, query_vec: list[float], limit: int = 30
) -> dict[int, int]:
    rows = conn.execute(
        """
        SELECT chunk_id, distance
        FROM chunks_vec
        WHERE embedding MATCH ? AND k = ?
        """,
        (serialize_f32(query_vec), limit),
    ).fetchall()
    return {int(row["chunk_id"]): idx for idx, row in enumerate(rows, start=1)}


def find_scripts(
    conn: sqlite3.Connection,
    config: Config,
    task: str,
    *,
    language: str | None = None,
    collection: str | None = None,
    top_k: int = 3,
    include_inbox: bool = False,
    mode: SearchMode = "hybrid+rerank",
    embedder: EmbeddingService | None = None,
    log: bool = True,
) -> FindResponse:
    """Search the script library using BM25, vector, RRF, and cross-encoder reranking."""
    if not task.strip():
        if log:
            log_event(conn, "find", agent=config.agent, query=task, payload={"hits": []})
            conn.commit()
        return FindResponse(
            hits=[],
            hint="No searchable terms in query. Write a new script, then call save_script.",
        )

    svc = embedder or (
        EmbeddingService.for_config(config) if mode != "bm25" else None
    )

    bm25_ranks = _bm25_chunk_ranks(conn, task, limit=30) if mode != "vector" else {}
    vec_ranks: dict[int, int] = {}
    if mode != "bm25" and svc is not None:
        query_vec = svc.embed_query(task)
        vec_ranks = _vector_chunk_ranks(conn, query_vec, limit=30)

    chunk_scores = rrf_fuse(bm25_ranks, vec_ranks, k=RRF_K)
    if not chunk_scores:
        if log:
            log_event(conn, "find", agent=config.agent, query=task, payload={"hits": []})
            conn.commit()
        return FindResponse(
            hits=[],
            hint="No good match. Write a new script, then call save_script.",
        )

    # Map chunks -> scripts (max score over chunks per script)
    chunk_ids = list(chunk_scores.keys())
    placeholders = ",".join("?" for _ in chunk_ids)
    allowed_trust = ("trusted", "inbox") if include_inbox else ("trusted",)
    trust_ph = ",".join("?" for _ in allowed_trust)

    clauses = [f"c.chunk_id IN ({placeholders})", f"s.trust IN ({trust_ph})"]
    params: list[object] = [*chunk_ids, *allowed_trust]
    if language:
        clauses.append("s.language = ?")
        params.append(language)
    if collection:
        clauses.append("s.collection = ?")
        params.append(collection)

    rows = conn.execute(
        f"""
        SELECT
            c.chunk_id,
            s.*,
            v.lines AS current_lines
        FROM chunks c
        JOIN scripts s ON s.id = c.script_id
        JOIN versions v ON v.script_id = s.id AND v.ver = s.current_ver
        WHERE {" AND ".join(clauses)}
        """,
        params,
    ).fetchall()

    script_best_rrf: dict[str, float] = {}
    script_rows: dict[str, sqlite3.Row] = {}
    for r in rows:
        sid = str(r["id"])
        cid = int(r["chunk_id"])
        sc = chunk_scores.get(cid, 0.0)
        if sid not in script_best_rrf or sc > script_best_rrf[sid]:
            script_best_rrf[sid] = sc
            script_rows[sid] = r

    candidate_ids = sorted(
        script_best_rrf.keys(), key=lambda s: script_best_rrf[s], reverse=True
    )[:RERANK_CANDIDATES]

    if not candidate_ids:
        if log:
            log_event(conn, "find", agent=config.agent, query=task, payload={"hits": []})
            conn.commit()
        return FindResponse(
            hits=[],
            hint="No good match. Write a new script, then call save_script.",
        )

    # Fetch summary chunk text for reranking
    summary_texts: dict[str, str] = {}
    if mode == "hybrid+rerank" and svc is not None:
        cand_ph = ",".join("?" for _ in candidate_ids)
        sum_rows = conn.execute(
            f"""
            SELECT script_id, text
            FROM chunks
            WHERE script_id IN ({cand_ph}) AND kind = 'summary'
            """,
            candidate_ids,
        ).fetchall()
        summary_texts = {str(sr["script_id"]): str(sr["text"]) for sr in sum_rows}
        passages = [summary_texts.get(sid, str(script_rows[sid]["title"])) for sid in candidate_ids]
        raw_logits = svc.rerank(task, passages)
        base_scores = {
            sid: normalize_rerank_score(
                logit, shift=RERANK_SIGMOID_SHIFT, temp=RERANK_SIGMOID_TEMP
            )
            for sid, logit in zip(candidate_ids, raw_logits, strict=False)
        }
    else:
        max_rrf = max(script_best_rrf[sid] for sid in candidate_ids) or 1.0
        base_scores = {sid: script_best_rrf[sid] / max_rrf for sid in candidate_ids}

    scored_hits: list[SearchHit] = []
    best_raw = 0.0
    for sid in candidate_ids:
        r = script_rows[sid]
        trust = str(r["trust"])
        successes = int(r["successes"])
        failures = int(r["failures"])
        total = successes + failures
        success_rate = round(successes / total, 2) if total > 0 else 0.0

        norm_score = base_scores[sid]
        best_raw = max(best_raw, norm_score)
        final_score = round(
            norm_score * TRUST_MULTIPLIER.get(trust, 1.0)
            + SUCCESS_BOOST * success_rate
            + RECENCY_BOOST * _recency_factor(str(r["updated_at"])),
            4,
        )

        params_raw = json.loads(r["params_json"]) if r["params_json"] else []
        deps_raw = json.loads(r["deps_json"]) if r["deps_json"] else []
        scored_hits.append(
            SearchHit(
                id=sid,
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
                score=final_score,
                lines=int(r["current_lines"]),
            )
        )

    scored_hits.sort(key=lambda h: h.score, reverse=True)
    if mode == "hybrid+rerank":
        filtered = [h for h in scored_hits if h.score >= config.min_score][:top_k]
    else:
        filtered = scored_hits[:top_k]

    if log:
        log_event(
            conn,
            "find",
            agent=config.agent,
            query=task,
            payload={"hits": [h.id for h in filtered], "mode": mode},
        )
        conn.commit()

    if not filtered:
        return FindResponse(
            hits=[],
            hint=(
                f"No good match (best score {best_raw:.2f}). "
                "Write a new script, then call save_script."
            ),
        )

    return FindResponse(
        hits=filtered,
        hint="Use copy_script(id, dest_dir) then edit; do not retype the code.",
    )
