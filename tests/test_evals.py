"""Tests for retrieval metrics and Claude Code token transcript parsing."""

from __future__ import annotations

import json
from pathlib import Path

from scripts_mcp.evals.retrieval import EvalMetrics, format_eval_markdown, load_eval_queries
from scripts_mcp.evals.tokens import parse_session_transcript, summarize_transcripts


def test_load_eval_queries_skips_null_query() -> None:
    path = Path(__file__).parent.parent / "evals" / "retrieval.jsonl"
    queries = load_eval_queries(path)
    matched = [q for q in queries if q.expected is not None]
    nomatch = [q for q in queries if q.expected is None]
    assert len(matched) >= 50
    assert len(nomatch) >= 10


def test_format_eval_markdown() -> None:
    md = format_eval_markdown(
        [
            EvalMetrics(
                config_name="hybrid+rerank",
                total_matched=50,
                total_nomatch=10,
                recall_at_1=0.88,
                recall_at_3=0.94,
                mrr=0.91,
                nomatch_accuracy=0.90,
                p50_ms=42.0,
                p95_ms=85.0,
                pos_scores=[],
                neg_scores=[],
            )
        ],
        min_score=0.35,
    )
    assert "hybrid+rerank" in md
    assert "0.940" in md


def test_token_transcript_parser(tmp_path: Path) -> None:
    jsonl = tmp_path / "sess-01.jsonl"
    records = [
        {"message": {"role": "user", "content": "hi"}},
        {
            "message": {
                "role": "assistant",
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "cache_read_input_tokens": 400,
                    "cache_creation_input_tokens": 20,
                },
            }
        },
        {
            "message": {
                "role": "assistant",
                "usage": {"input_tokens": 80, "output_tokens": 30},
            }
        },
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")

    usage = parse_session_transcript(jsonl)
    assert usage.turns == 2
    assert usage.input_tokens == 180
    assert usage.output_tokens == 80
    assert usage.cache_read_tokens == 400
    assert usage.total_tokens == 680

    table = summarize_transcripts(tmp_path)
    assert "sess-01" in table
    assert "| 2 | 80 |" in table
