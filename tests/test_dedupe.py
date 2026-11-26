"""Tests for exact, MinHash/LSH near-duplicate, and semantic cosine deduplication."""

from __future__ import annotations

from pathlib import Path

from scripts_mcp.config import Config
from scripts_mcp.db import connect, init_schema
from scripts_mcp.dedupe import cosine_similarity, exact_hash, find_near_duplicate
from scripts_mcp.ingest import save_script


def test_exact_hash_normalizes_whitespace() -> None:
    a = "print(1)   \r\nprint(2)\t\r\n"
    b = "print(1)\nprint(2)\n\n"
    assert exact_hash(a) == exact_hash(b)


def test_minhash_near_duplicate_and_semantic_duplicate(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    code1 = "\n".join(
        [
            "# Original script",
            "import csv",
            "def clean_rows(items):",
            "    out = []",
            "    for item in items:",
            "        val = item.strip()",
            "        if val:",
            "            out.append(val)",
            "    return out",
            "print(clean_rows([' a ', ' b ']))",
        ]
    )
    f1 = tmp_path / "s1.py"
    f1.write_text(code1, encoding="utf-8")
    r1 = save_script(
        conn,
        cfg,
        path=f1,
        title="Clean CSV rows",
        description="Strips whitespace and removes empty items from CSV rows.",
        collection="csv-data",
    )
    assert r1.status == "inbox"

    # Near duplicate: different comments and extra blank line
    code2 = "\n".join(
        [
            "# Slightly edited copy",
            "import csv",
            "def clean_rows(items):",
            "    out = []",
            "    for item in items:",
            "        val = item.strip()",
            "        if val:",
            "            out.append(val)",
            "",
            "    return out",
            "print(clean_rows([' a ', ' b ']))",
        ]
    )
    assert find_near_duplicate(conn, code2, "python") == r1.id

    f2 = tmp_path / "s2.py"
    f2.write_text(code2, encoding="utf-8")
    r2 = save_script(
        conn,
        cfg,
        path=f2,
        title="Clean CSV rows copy",
        description="Strips whitespace and drops blank items.",
        collection="csv-data",
    )
    assert r2.status == "inbox"
    assert "Near-duplicate candidate" in r2.reason

    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) > 0.99
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    conn.close()
