"""Phase 0 spike: verify sqlite-vec and fastembed on this Windows Python environment."""

from __future__ import annotations

import sqlite3
import struct
import time
from pathlib import Path

import sqlite_vec
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder


def _serialize_f32(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def main() -> None:
    models_dir = Path.home() / ".scripts-mcp" / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    # 1. Verify sqlite3 + sqlite-vec
    conn = sqlite3.connect(":memory:")
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)

    vec_version = conn.execute("SELECT vec_version()").fetchone()[0]
    print(f"SQLite version: {sqlite3.sqlite_version}")
    print(f"sqlite-vec version: {vec_version}")

    # 2. Verify fastembed TextEmbedding
    t0 = time.perf_counter()
    embedder = TextEmbedding(
        model_name="BAAI/bge-small-en-v1.5",
        cache_dir=str(models_dir),
    )
    t_load = time.perf_counter() - t0

    sentences = [
        "Make an Excel report with bold headers and auto column width",
        "Rename all jpg files in a folder by EXIF date taken",
    ]
    t1 = time.perf_counter()
    embeddings = [list(map(float, emb)) for emb in embedder.embed(sentences)]
    t_embed = time.perf_counter() - t1

    dims = len(embeddings[0])
    print(
        f"TextEmbedding BAAI/bge-small-en-v1.5: dims={dims}, "
        f"load={t_load:.2f}s, embed_2={t_embed * 1000:.1f}ms"
    )
    assert dims == 384, f"Expected 384 dims, got {dims}"

    # 3. Verify vec0 virtual table + KNN query
    conn.execute(
        "CREATE VIRTUAL TABLE chunks_vec USING "
        "vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[384])"
    )
    for idx, emb in enumerate(embeddings, start=1):
        conn.execute(
            "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?, ?)",
            (idx, _serialize_f32(emb)),
        )

    query_emb = list(map(float, next(iter(embedder.embed(["export data to xlsx spreadsheet"])))))
    rows = conn.execute(
        "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k = 1",
        (_serialize_f32(query_emb),),
    ).fetchall()
    print(f"vec0 KNN top match: chunk_id={rows[0][0]}, distance={rows[0][1]:.4f}")
    assert rows[0][0] == 1, f"Expected chunk_id=1, got {rows[0][0]}"

    # 4. Verify TextCrossEncoder supported models + smoke test
    supported = TextCrossEncoder.list_supported_models()
    model_names = [m["model"] for m in supported]
    print(f"TextCrossEncoder supported models count: {len(model_names)}")
    for target in ("Xenova/ms-marco-MiniLM-L-6-v2", "BAAI/bge-reranker-base"):
        print(f"  {target}: supported={target in model_names}")

    t2 = time.perf_counter()
    reranker = TextCrossEncoder(
        model_name="Xenova/ms-marco-MiniLM-L-6-v2",
        cache_dir=str(models_dir),
    )
    t_rload = time.perf_counter() - t2
    t3 = time.perf_counter()
    scores = list(reranker.rerank("export data to xlsx spreadsheet", sentences))
    t_rerank = time.perf_counter() - t3
    print(
        f"TextCrossEncoder Xenova/ms-marco-MiniLM-L-6-v2: "
        f"load={t_rload:.2f}s, rerank_2={t_rerank * 1000:.1f}ms, scores={scores}"
    )


if __name__ == "__main__":
    main()
