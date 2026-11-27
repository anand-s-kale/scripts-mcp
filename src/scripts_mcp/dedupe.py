"""Deduplication helpers: exact SHA-256, MinHash/LSH, and semantic cosine similarity."""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from pathlib import Path

from datasketch import MinHash, MinHashLSH

from scripts_mcp.models import Language

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+|==|!=|<=|>=|->|[{}()\[\].,:;+\-*/=<>]")


def normalize_text(text: str) -> str:
    """Normalize line endings and strip trailing whitespace per line."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).strip() + "\n"


def exact_hash(text: str) -> str:
    """Compute SHA-256 hex digest of normalized script text."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def strip_comments(code: str, language: Language) -> str:
    """Remove single-line and block comments from source code."""
    if language == "python":
        out = re.sub(r"(?m)#.*$", "", code)
        return out
    if language in ("javascript", "typescript"):
        out = re.sub(r"/\*.*?\*/", "", code, flags=re.DOTALL)
        out = re.sub(r"(?m)//.*$", "", out)
        return out
    if language == "powershell":
        out = re.sub(r"<#.*?#>", "", code, flags=re.DOTALL)
        out = re.sub(r"(?m)#.*$", "", out)
        return out
    if language == "bash":
        return re.sub(r"(?m)#.*$", "", code)
    return re.sub(r"(?im)^\s*(REM\b|::).*$", "", code)


def code_shingles(code: str, language: Language, k: int = 5) -> list[str]:
    """Generate k-token shingles from comment-stripped code."""
    cleaned = strip_comments(code, language)
    tokens = _TOKEN_RE.findall(cleaned)
    if len(tokens) < k:
        return [" ".join(tokens)] if tokens else []
    return [" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)]


def build_minhash(code: str, language: Language, num_perm: int = 128) -> MinHash:
    """Build a MinHash signature over 5-token code shingles."""
    mh = MinHash(num_perm=num_perm)
    for shingle in code_shingles(code, language):
        mh.update(shingle.encode("utf-8"))
    return mh


def find_near_duplicate(
    conn: sqlite3.Connection,
    code: str,
    language: Language,
    *,
    num_perm: int = 128,
    threshold: float = 0.8,
    exclude_id: str | None = None,
) -> str | None:
    """Find a near-duplicate script in the same language via MinHash LSH."""
    rows = conn.execute(
        """
        SELECT s.id, v.path
        FROM scripts s
        JOIN versions v ON v.script_id = s.id AND v.ver = s.current_ver
        WHERE s.language = ? AND s.trust IN ('trusted', 'inbox')
        """,
        (language,),
    ).fetchall()
    if not rows:
        return None

    lsh = MinHashLSH(threshold=threshold, num_perm=num_perm)
    target_mh = build_minhash(code, language, num_perm=num_perm)

    for row in rows:
        sid = str(row["id"])
        if exclude_id and sid == exclude_id:
            continue
        p = Path(str(row["path"]))
        if not p.is_file():
            continue
        other_code = p.read_text(encoding="utf-8", errors="replace")
        mh = build_minhash(other_code, language, num_perm=num_perm)
        lsh.insert(sid, mh)

    matches = lsh.query(target_mh)
    return str(matches[0]) if matches else None


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two float vectors."""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def find_semantic_duplicate(
    conn: sqlite3.Connection,
    summary_vec: list[float],
    language: Language,
    *,
    threshold: float = 0.92,
    exclude_id: str | None = None,
) -> str | None:
    """Find a semantic duplicate in the same language via summary chunk cosine similarity."""
    from scripts_mcp.db import deserialize_f32, has_vec_table

    if not has_vec_table(conn):
        return None

    rows = conn.execute(
        """
        SELECT c.script_id, v.embedding
        FROM chunks c
        JOIN scripts s ON s.id = c.script_id
        JOIN chunks_vec v ON v.chunk_id = c.chunk_id
        WHERE c.kind = 'summary'
          AND s.language = ?
          AND s.trust IN ('trusted', 'inbox')
        """,
        (language,),
    ).fetchall()

    best_id: str | None = None
    best_sim = threshold
    for row in rows:
        sid = str(row["script_id"])
        if exclude_id and sid == exclude_id:
            continue
        vec = deserialize_f32(bytes(row["embedding"]))
        sim = cosine_similarity(summary_vec, vec)
        if sim >= best_sim:
            best_sim = sim
            best_id = sid
    return best_id
