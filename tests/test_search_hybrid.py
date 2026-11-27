"""Tests for RRF math, sigmoid normalization, hybrid semantic search, reindex, and latency."""

from __future__ import annotations

import math
import random
import statistics
import time
from pathlib import Path

import pytest

from scripts_mcp.config import Config
from scripts_mcp.db import ModelMismatchError, connect, has_sqlite_vec, init_schema, serialize_f32
from scripts_mcp.embed import EmbeddingService, has_fastembed, normalize_rerank_score
from scripts_mcp.ingest import ingest_folder, rebuild_index_from_disk, reindex_library, save_script
from scripts_mcp.models import ChunkRecord, ScriptMeta, ScriptVersion, utc_now_iso
from scripts_mcp.search import find_scripts, rrf_fuse


def test_rrf_math_on_hand_made_example() -> None:
    bm25 = {10: 1, 20: 2, 30: 3}
    vec = {20: 1, 40: 2, 10: 4}
    scores = rrf_fuse(bm25, vec, k=60)
    assert math.isclose(scores[10], 1 / 61 + 1 / 64, rel_tol=1e-9)
    assert math.isclose(scores[20], 1 / 62 + 1 / 61, rel_tol=1e-9)
    assert math.isclose(scores[30], 1 / 63, rel_tol=1e-9)
    assert math.isclose(scores[40], 1 / 62, rel_tol=1e-9)
    assert scores[20] > scores[10] > scores[40] > scores[30]


def test_sigmoid_normalization_prevents_negative_logit_inversion() -> None:
    # Even with raw negative logits, higher logit -> higher normalized score,
    # and multiplying by 0.7 (inbox) lowers the score instead of raising it.
    s_high = normalize_rerank_score(-2.0)
    s_low = normalize_rerank_score(-11.0)
    assert 0.0 < s_low < s_high < 1.0
    assert s_high * 0.7 < s_high * 1.0


@pytest.mark.skipif(
    not (has_fastembed() and has_sqlite_vec()),
    reason="requires optional [local-embeddings] extra",
)
def test_zero_keyword_overlap_semantic_search_finds_fixture(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", min_score=0.0, search_mode="hybrid")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    fixtures_dir = Path(__file__).parent / "fixtures" / "scripts"
    ingest_folder(
        conn, cfg, fixtures_dir, trust="trusted", source="fixtures", embed_vectors=True
    )

    # Query with zero keyword overlap with "excel/make-report"
    # (no "excel", "report", "openpyxl", "xlsx", "header")
    res = find_scripts(
        conn,
        cfg,
        "export tabular records into a formatted Microsoft spreadsheet workbook",
        mode="hybrid",
        top_k=3,
    )
    assert res.hits
    assert "excel/make-report" in [h.id for h in res.hits]
    conn.close()


def test_model_mismatch_reindex_and_rebuild_index(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    p = tmp_path / "s.py"
    p.write_text("print('hello world')\n", encoding="utf-8")
    save_script(
        conn,
        cfg,
        path=p,
        title="Hello World",
        description="Prints hello world",
        collection="misc",
        trust="trusted",
    )

    # Opening with a different embed_model and check_model=True must raise ModelMismatchError
    other_cfg = Config(data_dir=cfg.data_dir, embed_model="different/model")
    with pytest.raises(ModelMismatchError, match="scripts-mcp reindex"):
        init_schema(
            conn,
            embed_model=other_cfg.embed_model,
            embed_dims=other_cfg.embed_dims,
            check_model=True,
        )

    # Reindex with original config succeeds
    count = reindex_library(conn, cfg)
    assert count == 1
    conn.close()

    # Delete index.db and rebuild from disk meta.json mirrors
    cfg.db_path.unlink()
    rebuilt = rebuild_index_from_disk(cfg)
    assert rebuilt == 1
    conn2 = connect(cfg.db_path)
    init_schema(conn2, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims, check_model=True)
    row = conn2.execute("SELECT id FROM scripts").fetchone()
    assert row is not None and row["id"] == "misc/hello-world"
    conn2.close()


@pytest.mark.skipif(
    not (has_fastembed() and has_sqlite_vec()),
    reason="requires optional [local-embeddings] extra",
)
def test_latency_on_1000_synthetic_scripts_under_400ms(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", min_score=0.0)
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    # Warm up models
    svc = EmbeddingService.for_config(cfg)
    base_vec = svc.embed_query("export spreadsheet data to excel")

    # Bulk-insert 1,000 synthetic scripts + chunks + vectors directly
    now = utc_now_iso()
    rng = random.Random(42)
    for i in range(1000):
        sid = f"synth/script-{i:04d}"
        title = f"Synthetic utility script {i}"
        desc = (
            "Export rows to Excel spreadsheet"
            if i == 500
            else f"Perform synthetic task number {i} on local files"
        )
        meta = ScriptMeta(
            id=sid,
            collection="synth",
            slug=f"script-{i:04d}",
            title=title,
            description=desc,
            language="python",
            trust="trusted",
            created_at=now,
            updated_at=now,
        )
        conn.execute(
            """
            INSERT INTO scripts (
              id, collection, slug, title, description, language, trust,
              current_ver, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'trusted', 1, ?, ?)
            """,
            (sid, meta.collection, meta.slug, title, desc, "python", now, now),
        )
        ver = ScriptVersion(
            script_id=sid, ver=1, path=str(tmp_path / f"{i}.py"), sha256=f"{i:064x}",
            lines=10, created_at=now,
        )
        conn.execute(
            "INSERT INTO versions (script_id, ver, path, sha256, lines, created_at) "
            "VALUES (?, 1, ?, ?, 10, ?)",
            (sid, ver.path, ver.sha256, now),
        )
        ch = ChunkRecord(script_id=sid, ver=1, kind="summary", name=title, text=f"{title}\n{desc}")
        cur = conn.execute(
            "INSERT INTO chunks (script_id, ver, kind, name, text) VALUES (?, 1, 'summary', ?, ?)",
            (sid, title, ch.text),
        )
        cid = int(cur.lastrowid or 0)
        vec = base_vec if i == 500 else [rng.uniform(-0.1, 0.1) for _ in range(cfg.embed_dims)]
        conn.execute(
            "INSERT INTO chunks_vec (chunk_id, embedding) VALUES (?, ?)",
            (cid, serialize_f32(vec)),
        )
    conn.commit()

    latencies_ms: list[float] = []
    for _ in range(10):
        t0 = time.perf_counter()
        res = find_scripts(conn, cfg, "export spreadsheet data to excel", embedder=svc, log=False)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        assert res.hits

    p95 = sorted(latencies_ms)[int(0.95 * len(latencies_ms)) - 1]
    med = statistics.median(latencies_ms)
    assert p95 < 400.0, f"p95 latency too high: {p95:.1f}ms (median {med:.1f}ms)"
    conn.close()
