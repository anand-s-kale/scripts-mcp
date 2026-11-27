"""Hybrid script search: BM25 + sqlite-vec + RRF + cross-encoder rerank."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import UTC, datetime
from typing import Literal, cast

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
from scripts_mcp.db import (
    content_tokens,
    escape_fts_query,
    has_vec_table,
    log_event,
    serialize_f32,
)
from scripts_mcp.embed import EmbeddingService, has_fastembed, normalize_rerank_score
from scripts_mcp.models import CatalogEntry, FindResponse, SearchHit

SearchMode = Literal["agent", "bm25", "vector", "hybrid", "hybrid+rerank"]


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


_WORD_RE = re.compile(r"[a-z0-9_]+")


def _bm25_chunk_scores(
    conn: sqlite3.Connection,
    query: str,
    limit: int = 30,
    *,
    use_content_tokens: bool = False,
) -> tuple[dict[int, int], dict[int, float]]:
    if use_content_tokens:
        q_tokens = content_tokens(query)
        fts_query = " OR ".join(f'"{t}"' for t in q_tokens)
    else:
        fts_query = escape_fts_query(query)
    if not fts_query:
        return {}, {}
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
    ranks: dict[int, int] = {}
    strengths: dict[int, float] = {}
    for idx, row in enumerate(rows, start=1):
        cid = int(row["chunk_id"])
        ranks[cid] = idx
        strengths[cid] = max(0.0, -float(row["rank_score"]))
    return ranks, strengths


def _bm25_chunk_ranks(conn: sqlite3.Connection, query: str, limit: int = 30) -> dict[int, int]:
    ranks, _ = _bm25_chunk_scores(conn, query, limit=limit)
    return ranks


def _token_matches(q_tok: str, text_lower: str, words: set[str]) -> bool:
    if q_tok in words or q_tok in text_lower:
        return True
    if len(q_tok) >= 5:
        prefix = q_tok[:5]
        return any(w.startswith(prefix) for w in words)
    return False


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


def _fetch_catalog_fallback(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    language: str | None,
    collection: str | None,
    include_inbox: bool,
    exclude_ids: set[str],
    limit: int,
    preferred_ids: list[str] | None = None,
    preferred_collections: set[str] | None = None,
    preferred_languages: set[str] | None = None,
) -> list[CatalogEntry]:
    if limit <= 0:
        return []
    allowed_trust = ("trusted", "inbox") if include_inbox else ("trusted",)
    trust_ph = ",".join("?" for _ in allowed_trust)
    clauses = [f"trust IN ({trust_ph})"]
    params: list[object] = [*allowed_trust]
    if language:
        clauses.append("language = ?")
        params.append(language)
    if collection:
        clauses.append("collection = ?")
        params.append(collection)
    if exclude_ids:
        ex_ph = ",".join("?" for _ in exclude_ids)
        clauses.append(f"id NOT IN ({ex_ph})")
        params.extend(sorted(exclude_ids))
    rows = conn.execute(
        f"""
        SELECT id, collection, language, title, description, tags_json, uses, updated_at
        FROM scripts
        WHERE {" AND ".join(clauses)}
        """,
        params,
    ).fetchall()

    q_tokens = content_tokens(query) or [
        t for t in _WORD_RE.findall(query.lower()) if len(t) >= 2
    ]
    pref_rank: dict[str, int] = {}
    if preferred_ids:
        total_pref = len(preferred_ids)
        for idx, pid in enumerate(preferred_ids):
            pref_rank[pid] = total_pref - idx
    pref_cols = set(preferred_collections or ())
    pref_langs = set(preferred_languages or ())
    q_words = set(_WORD_RE.findall(query.lower()))

    scored: list[tuple[tuple[int, int, int, int, str], CatalogEntry]] = []
    for r in rows:
        sid = str(r["id"])
        col = str(r["collection"])
        lang = str(r["language"])
        title = str(r["title"])
        desc = str(r["description"] or "")
        tags_raw = json.loads(r["tags_json"]) if r["tags_json"] else []
        tags = [str(t) for t in tags_raw[:5]]

        combined = f"{sid} {col} {lang} {title} {desc} {' '.join(tags)}".lower()
        words = set(_WORD_RE.findall(combined))
        overlap = sum(1 for qt in q_tokens if _token_matches(qt, combined, words))
        col_lang_bonus = (2 if (col in pref_cols or col.lower() in q_words) else 0) + (
            1 if (lang in pref_langs or lang.lower() in q_words) else 0
        )
        sort_key = (
            pref_rank.get(sid, 0),
            overlap,
            col_lang_bonus,
            int(r["uses"]),
            str(r["updated_at"]),
        )
        scored.append(
            (
                sort_key,
                CatalogEntry(id=sid, language=lang, title=title, tags=tags),
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [entry for _, entry in scored[:limit]]


def find_scripts(
    conn: sqlite3.Connection,
    config: Config,
    task: str,
    *,
    language: str | None = None,
    collection: str | None = None,
    top_k: int = 3,
    include_inbox: bool = False,
    mode: SearchMode | None = None,
    embedder: EmbeddingService | None = None,
    log: bool = True,
) -> FindResponse:
    """Search the script library (agent-first BM25+catalog or optional vector+rerank)."""
    active_mode: SearchMode = mode or cast(SearchMode, config.search_mode)
    if active_mode in ("vector", "hybrid", "hybrid+rerank") and embedder is None:
        if not (has_fastembed() and has_vec_table(conn)):
            active_mode = "agent"

    if not task.strip():
        catalog = (
            _fetch_catalog_fallback(
                conn,
                query=task,
                language=language,
                collection=collection,
                include_inbox=include_inbox,
                exclude_ids=set(),
                limit=config.catalog_fallback_limit,
            )
            if active_mode == "agent"
            else []
        )
        if log:
            log_event(conn, "find", agent=config.agent, query=task, payload={"hits": []})
            conn.commit()
        return FindResponse(
            hits=[],
            hint="No searchable terms in query. Write a new script, then call save_script.",
            catalog=catalog,
            mode=active_mode,
        )

    use_vectors = active_mode in ("vector", "hybrid", "hybrid+rerank")
    svc = embedder or (EmbeddingService.for_config(config) if use_vectors else None)

    q_tokens = content_tokens(task) if active_mode == "agent" else []
    bm25_strengths: dict[int, float] = {}
    if active_mode != "vector":
        bm25_ranks, bm25_strengths = _bm25_chunk_scores(
            conn, task, limit=30, use_content_tokens=(active_mode == "agent")
        )
    else:
        bm25_ranks = {}
    vec_ranks: dict[int, int] = {}
    if use_vectors and svc is not None:
        query_vec = svc.embed_query(task)
        vec_ranks = _vector_chunk_ranks(conn, query_vec, limit=30)

    chunk_scores = rrf_fuse(bm25_ranks, vec_ranks, k=RRF_K)
    if not chunk_scores:
        catalog = (
            _fetch_catalog_fallback(
                conn,
                query=task,
                language=language,
                collection=collection,
                include_inbox=include_inbox,
                exclude_ids=set(),
                limit=config.catalog_fallback_limit,
            )
            if active_mode == "agent"
            else []
        )
        if log:
            log_event(
                conn,
                "find",
                agent=config.agent,
                query=task,
                payload={"hits": [], "mode": active_mode, "catalog_count": len(catalog)},
            )
            conn.commit()
        hint = (
            "No exact keyword match; inspect 'catalog' using your own reasoning and call "
            "get_script(id) or copy_script(id, dest_dir) if one fits, else write a new script "
            "and call save_script."
            if catalog
            else "No good match. Write a new script, then call save_script."
        )
        return FindResponse(hits=[], hint=hint, catalog=catalog, mode=active_mode)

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
            c.text AS chunk_text,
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
    script_best_bm25: dict[str, float] = {}
    script_texts: dict[str, list[str]] = {}
    script_rows: dict[str, sqlite3.Row] = {}
    for r in rows:
        sid = str(r["id"])
        cid = int(r["chunk_id"])
        sc = chunk_scores.get(cid, 0.0)
        if sid not in script_best_rrf or sc > script_best_rrf[sid]:
            script_best_rrf[sid] = sc
            script_rows[sid] = r
        bm_s = bm25_strengths.get(cid, 0.0)
        if sid not in script_best_bm25 or bm_s > script_best_bm25[sid]:
            script_best_bm25[sid] = bm_s
        if sid not in script_texts:
            script_texts[sid] = [
                str(r["title"]),
                str(r["description"]),
                str(r["tags_json"] or ""),
                str(r["deps_json"] or ""),
            ]
        script_texts[sid].append(str(r["chunk_text"] or ""))

    candidate_limit = RERANK_CANDIDATES if active_mode == "hybrid+rerank" else max(top_k, 10)
    candidate_ids = sorted(
        script_best_rrf.keys(), key=lambda s: script_best_rrf[s], reverse=True
    )[:candidate_limit]

    if not candidate_ids:
        catalog = (
            _fetch_catalog_fallback(
                conn,
                query=task,
                language=language,
                collection=collection,
                include_inbox=include_inbox,
                exclude_ids=set(),
                limit=config.catalog_fallback_limit,
            )
            if active_mode == "agent"
            else []
        )
        if log:
            log_event(
                conn,
                "find",
                agent=config.agent,
                query=task,
                payload={"hits": [], "mode": active_mode, "catalog_count": len(catalog)},
            )
            conn.commit()
        hint = (
            "No exact keyword match; inspect 'catalog' using your own reasoning and call "
            "get_script(id) or copy_script(id, dest_dir) if one fits, else write a new script "
            "and call save_script."
            if catalog
            else "No good match. Write a new script, then call save_script."
        )
        return FindResponse(hits=[], hint=hint, catalog=catalog, mode=active_mode)

    # Fetch summary chunk text for reranking when in hybrid+rerank
    summary_texts: dict[str, str] = {}
    if active_mode == "hybrid+rerank" and svc is not None:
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
    elif active_mode == "agent":
        base_scores = {}
        denom = max(1, len(q_tokens))
        for sid in candidate_ids:
            combined = " ".join(script_texts.get(sid, [])).lower()
            words = set(_WORD_RE.findall(combined))
            matched = sum(1 for qt in q_tokens if _token_matches(qt, combined, words))
            coverage = matched / denom
            bm25_conf = 1.0 - math.exp(-script_best_bm25.get(sid, 0.0) / 6.0)
            base_scores[sid] = 0.65 * coverage + 0.35 * bm25_conf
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
    if active_mode == "hybrid+rerank":
        filtered = [h for h in scored_hits if h.score >= config.min_score][:top_k]
    elif active_mode == "agent":
        filtered = [h for h in scored_hits if h.score >= config.agent_min_score][:top_k]
    else:
        filtered = scored_hits[:top_k]

    if active_mode == "agent" and not filtered:
        pref_cols = {str(script_rows[sid]["collection"]) for sid in candidate_ids[:3]}
        pref_langs = {str(script_rows[sid]["language"]) for sid in candidate_ids[:3]}
        catalog = _fetch_catalog_fallback(
            conn,
            query=task,
            language=language,
            collection=collection,
            include_inbox=include_inbox,
            exclude_ids=set(),
            limit=config.catalog_fallback_limit,
            preferred_ids=candidate_ids,
            preferred_collections=pref_cols,
            preferred_languages=pref_langs,
        )
    else:
        catalog = []

    if log:
        log_event(
            conn,
            "find",
            agent=config.agent,
            query=task,
            payload={"hits": [h.id for h in filtered], "mode": active_mode},
        )
        conn.commit()

    if not filtered:
        hint = (
            "No exact keyword match; inspect 'catalog' using your own reasoning and call "
            "get_script(id) or copy_script(id, dest_dir) if one fits, else write a new script "
            "and call save_script."
            if catalog
            else (
                f"No good match (best score {best_raw:.2f}). "
                "Write a new script, then call save_script."
            )
        )
        return FindResponse(hits=[], hint=hint, catalog=catalog, mode=active_mode)

    return FindResponse(
        hits=filtered,
        hint="Use copy_script(id, dest_dir) then edit; do not retype the code.",
        catalog=catalog,
        mode=active_mode,
    )
