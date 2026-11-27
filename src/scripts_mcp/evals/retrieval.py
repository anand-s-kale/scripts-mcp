"""Retrieval evaluation suite: Recall@1, Recall@3, MRR, no-match accuracy, latency."""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from scripts_mcp.config import Config
from scripts_mcp.db import connect, has_sqlite_vec, init_schema
from scripts_mcp.embed import EmbeddingService, has_fastembed
from scripts_mcp.ingest import ingest_folder
from scripts_mcp.search import SearchMode, find_scripts


@dataclass(frozen=True)
class EvalQuery:
    query: str
    expected: str | None
    language: str | None = None


@dataclass
class EvalMetrics:
    config_name: str
    total_matched: int
    total_nomatch: int
    recall_at_1: float
    recall_at_3: float
    mrr: float
    nomatch_accuracy: float
    p50_ms: float
    p95_ms: float
    pos_scores: list[float]
    neg_scores: list[float]


def load_eval_queries(jsonl_path: Path) -> list[EvalQuery]:
    """Load retrieval eval queries from a JSONL file (skipping null/empty queries)."""
    queries: list[EvalQuery] = []
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        q = row.get("query")
        if not isinstance(q, str) or not q.strip():
            continue
        queries.append(
            EvalQuery(
                query=q,
                expected=row.get("expected"),
                language=row.get("language"),
            )
        )
    return queries


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(pct * (len(ordered) - 1)))))
    return ordered[idx]


def evaluate_config(
    *,
    name: str,
    mode: SearchMode,
    queries: list[EvalQuery],
    fixtures_dir: Path,
    embed_model: str = "BAAI/bge-small-en-v1.5",
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2",
    query_prefix: str = "",
    min_score: float = 0.08,
    agent_min_score: float = 0.42,
) -> EvalMetrics:
    """Ingest fixtures into a temporary library and evaluate one search config."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        env_models = os.environ.get("SCRIPTS_MCP_MODELS_DIR")
        models_dir = (
            Path(env_models).expanduser().resolve()
            if env_models
            else Path.home() / ".scripts-mcp" / "models"
        )
        cfg = Config(
            data_dir=tmp_path / ".scripts-mcp",
            embed_model=embed_model,
            rerank_model=rerank_model,
            query_prefix=query_prefix,
            min_score=min_score,
            agent_min_score=agent_min_score,
            search_mode=mode,
            models_dir_override=models_dir,
        )
        cfg.ensure_dirs()
        conn = connect(cfg.db_path)
        init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
        svc = (
            EmbeddingService.for_config(cfg)
            if mode in ("vector", "hybrid", "hybrid+rerank") and has_fastembed()
            else None
        )

        ingest_folder(
            conn,
            cfg,
            fixtures_dir,
            trust="trusted",
            source="eval",
            embedder=svc,
        )

        # Warm up models once before timing
        _ = find_scripts(conn, cfg, "excel report", mode=mode, embedder=svc, log=False)

        r1 = 0
        r3 = 0
        rr_sum = 0.0
        matched_n = 0
        nomatch_n = 0
        nomatch_ok = 0
        latencies: list[float] = []
        pos_scores: list[float] = []
        neg_scores: list[float] = []

        for item in queries:
            t0 = time.perf_counter()
            res = find_scripts(
                conn,
                cfg,
                item.query,
                language=item.language,
                top_k=3,
                mode=mode,
                embedder=svc,
                log=False,
            )
            latencies.append((time.perf_counter() - t0) * 1000.0)
            hit_ids = [h.id for h in res.hits]

            if item.expected is None:
                nomatch_n += 1
                if not hit_ids:
                    nomatch_ok += 1
                if res.hits:
                    neg_scores.append(res.hits[0].score)
                else:
                    neg_scores.append(0.0)
            else:
                matched_n += 1
                if res.hits:
                    pos_scores.append(res.hits[0].score)
                if hit_ids and hit_ids[0] == item.expected:
                    r1 += 1
                if item.expected in hit_ids:
                    r3 += 1
                    rank = hit_ids.index(item.expected) + 1
                    rr_sum += 1.0 / rank

        conn.close()
        return EvalMetrics(
            config_name=name,
            total_matched=matched_n,
            total_nomatch=nomatch_n,
            recall_at_1=r1 / matched_n if matched_n else 0.0,
            recall_at_3=r3 / matched_n if matched_n else 0.0,
            mrr=rr_sum / matched_n if matched_n else 0.0,
            nomatch_accuracy=nomatch_ok / nomatch_n if nomatch_n else 0.0,
            p50_ms=_percentile(latencies, 0.50),
            p95_ms=_percentile(latencies, 0.95),
            pos_scores=pos_scores,
            neg_scores=neg_scores,
        )


def format_eval_markdown(
    results: list[EvalMetrics], min_score: float, agent_min_score: float = 0.42
) -> str:
    """Format retrieval evaluation metrics as a Markdown report."""
    lines = [
        f"# Retrieval Evaluation Report ({date.today().isoformat()})",
        "",
        f"- `MIN_SCORE`: `{min_score}`",
        f"- `AGENT_MIN_SCORE`: `{agent_min_score}`",
        "",
        "| Config | Recall@1 | Recall@3 | MRR | No-Match Acc | p50 (ms) | p95 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for m in results:
        lines.append(
            f"| {m.config_name} | {m.recall_at_1:.3f} | {m.recall_at_3:.3f} | "
            f"{m.mrr:.3f} | {m.nomatch_accuracy:.3f} | {m.p50_ms:.1f} | {m.p95_ms:.1f} |"
        )
    return "\n".join(lines) + "\n"


def run_retrieval_eval(
    *,
    jsonl_path: Path,
    fixtures_dir: Path,
    configs: str = "all",
    out_path: Path | None = None,
    min_score: float | None = None,
) -> tuple[list[EvalMetrics], Path]:
    """Run retrieval eval across requested configurations and write Markdown report."""
    cfg = Config()
    ms = cfg.min_score if min_score is None else min_score
    ams = cfg.agent_min_score
    queries = load_eval_queries(jsonl_path)

    matrix: list[tuple[str, SearchMode, str]] = [
        ("agent", "agent", ""),
        ("bm25", "bm25", ""),
    ]
    if has_fastembed() and has_sqlite_vec():
        matrix.extend(
            [
                ("vector", "vector", ""),
                ("hybrid", "hybrid", ""),
                ("hybrid+rerank", "hybrid+rerank", ""),
                (
                    "hybrid+rerank+prefix",
                    "hybrid+rerank",
                    "Represent this sentence for searching relevant passages: ",
                ),
            ]
        )
    if configs != "all":
        wanted = {c.strip() for c in configs.split(",") if c.strip()}
        matrix = [m for m in matrix if m[0] in wanted]

    results: list[EvalMetrics] = []
    for name, mode, prefix in matrix:
        results.append(
            evaluate_config(
                name=name,
                mode=mode,
                queries=queries,
                fixtures_dir=fixtures_dir,
                query_prefix=prefix,
                min_score=ms,
                agent_min_score=ams,
            )
        )

    report_path = out_path or Path(f"evals/results/{date.today().isoformat()}-retrieval.md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(format_eval_markdown(results, ms, ams), encoding="utf-8")
    return results, report_path
