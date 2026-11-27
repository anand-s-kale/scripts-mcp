"""Curator Step 2: ingest inbox items with secret scan and MeMo-style synthetic_query chunks."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from pydantic import BaseModel, Field

from scripts_mcp.config import Config
from scripts_mcp.curator.group import ensure_taxonomy
from scripts_mcp.curator.llm import CuratorLLM
from scripts_mcp.db import has_vec_table, serialize_f32
from scripts_mcp.embed import EmbeddingService, has_fastembed
from scripts_mcp.ingest import save_script
from scripts_mcp.models import SCRIPT_EXTENSIONS
from scripts_mcp.secrets import scan_secrets


class DescribeResult(BaseModel):
    """Structured metadata + MeMo-style synthetic queries returned by the curator LLM."""

    title: str
    description: str = Field(max_length=300)
    usage: str | None = None
    params: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    collection: str = "uncategorised"
    synthetic_queries: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)


def _find_script_in_dir(item_dir: Path) -> Path | None:
    for p in sorted(item_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in SCRIPT_EXTENSIONS:
            return p
    return None


def _build_describe_prompt(code: str, taxonomy: list[str]) -> str:
    tax_str = ", ".join(taxonomy)
    return (
        "Analyze this script and return ONLY JSON with keys: "
        "title, description (<=300 chars), usage, params (list of CLI flag strings), "
        f"tags (list), collection (pick one from: {tax_str}), "
        "synthetic_queries (3-5 natural language user task phrasings for finding this script), "
        "entities (key libraries/tools/APIs used).\n\n"
        f"```text\n{code[:6000]}\n```"
    )


def add_synthetic_query_chunk(
    conn: sqlite3.Connection,
    config: Config,
    script_id: str,
    ver: int,
    synthetic_queries: list[str],
    entities: list[str],
    *,
    embedder: EmbeddingService | None = None,
) -> int | None:
    """Index a MeMo-style synthetic_query chunk into chunks, chunks_fts, and chunks_vec."""
    parts = [q.strip() for q in synthetic_queries if q.strip()]
    ent = [e.strip() for e in entities if e.strip()]
    if not parts and not ent:
        return None
    text = "\n".join(parts)
    if ent:
        text += f"\nEntities: {', '.join(ent)}"

    cur = conn.execute(
        """
        INSERT INTO chunks (script_id, ver, kind, name, start_line, end_line, text)
        VALUES (?, ?, 'synthetic_query', 'synthetic_queries', 1, 1, ?)
        """,
        (script_id, ver, text),
    )
    if cur.lastrowid is None:
        return None
    cid = int(cur.lastrowid)
    use_vec = has_vec_table(conn) and (
        embedder is not None
        or (config.search_mode in ("vector", "hybrid", "hybrid+rerank") and has_fastembed())
    )
    if use_vec:
        svc = embedder or EmbeddingService.for_config(config)
        vec = svc.embed_texts([text], batch_size=1)[0]
        conn.execute(
            "INSERT INTO chunks_vec (chunk_id, embedding) VALUES (?, ?)",
            (cid, serialize_f32(vec)),
        )
    return cid


def ingest_inbox(
    conn: sqlite3.Connection,
    config: Config,
    llm: CuratorLLM | None = None,
    *,
    dry_run: bool = False,
    embedder: EmbeddingService | None = None,
) -> dict[str, list[str]]:
    """Process all captured scripts in inbox/."""
    report: dict[str, list[str]] = {"ingested": [], "rejected": [], "skipped": []}
    if not config.inbox_dir.is_dir():
        return report

    taxonomy = ensure_taxonomy(config)
    svc = embedder or (
        EmbeddingService.for_config(config)
        if (
            config.search_mode in ("vector", "hybrid", "hybrid+rerank")
            and has_fastembed()
            and has_vec_table(conn)
        )
        else None
    )

    for item_dir in sorted(config.inbox_dir.iterdir()):
        if not item_dir.is_dir() or item_dir.name.startswith("_"):
            continue
        script_file = _find_script_in_dir(item_dir)
        if script_file is None:
            report["skipped"].append(item_dir.name)
            continue

        content = script_file.read_text(encoding="utf-8", errors="replace")
        if scan_secrets(content):
            report["rejected"].append(item_dir.name)
            if not dry_run:
                rej_dir = config.inbox_dir / "_rejected"
                rej_dir.mkdir(parents=True, exist_ok=True)
                dest = rej_dir / item_dir.name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.move(str(item_dir), str(dest))
            continue

        meta_desc: DescribeResult | None = None
        if llm is not None:
            meta_desc = llm.complete_json(_build_describe_prompt(content, taxonomy), DescribeResult)

        if meta_desc is None:
            capture_path = item_dir / "capture.json"
            orig_name = script_file.stem
            if capture_path.is_file():
                cap = json.loads(capture_path.read_text(encoding="utf-8"))
                orig_name = Path(str(cap.get("original_path", orig_name))).stem
            meta_desc = DescribeResult(
                title=orig_name.replace("_", " ").replace("-", " ").title(),
                description=f"Captured script {orig_name}",
                collection="uncategorised",
            )

        chosen_collection = (
            meta_desc.collection if meta_desc.collection in taxonomy else "uncategorised"
        )
        if dry_run:
            report["ingested"].append(f"dry-run:{chosen_collection}/{item_dir.name}")
            continue

        res = save_script(
            conn,
            config,
            path=script_file,
            title=meta_desc.title,
            description=meta_desc.description[:300],
            collection=chosen_collection,
            usage=meta_desc.usage,
            params=meta_desc.params,
            tags=meta_desc.tags,
            source="curator",
            embedder=svc,
        )
        if res.id and res.status == "inbox":
            add_synthetic_query_chunk(
                conn,
                config,
                res.id,
                1,
                meta_desc.synthetic_queries,
                meta_desc.entities,
                embedder=svc,
            )
            conn.commit()
            report["ingested"].append(res.id)
            shutil.rmtree(item_dir, ignore_errors=True)
        elif res.status == "duplicate":
            report["skipped"].append(f"duplicate:{res.id}")
            shutil.rmtree(item_dir, ignore_errors=True)
        else:
            report["rejected"].append(item_dir.name)

    return report
