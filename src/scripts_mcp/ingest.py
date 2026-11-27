"""Script ingestion pipeline: validation, secret scan, dep extraction, dedupe, indexing."""

from __future__ import annotations

import ast
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

from scripts_mcp.chunking import chunk_script
from scripts_mcp.config import (
    MINHASH_LSH_THRESHOLD,
    MINHASH_NUM_PERM,
    SEMANTIC_DUPE_THRESHOLD,
    Config,
)
from scripts_mcp.db import (
    connect,
    fetch_script_meta,
    has_vec_table,
    init_schema,
    insert_version,
    log_event,
    recreate_vec_table,
    replace_chunks,
    upsert_script,
)
from scripts_mcp.dedupe import (
    exact_hash,
    find_near_duplicate,
    find_semantic_duplicate,
)
from scripts_mcp.embed import EmbeddingService, has_fastembed
from scripts_mcp.models import (
    ChunkRecord,
    DepSpec,
    Language,
    ParamSpec,
    SaveResponse,
    ScriptMeta,
    ScriptVersion,
    detect_language,
    language_extension,
    slugify,
    utc_now_iso,
)
from scripts_mcp.secrets import scan_secrets
from scripts_mcp.store import script_dir, write_meta_mirror

_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+.*?\s+from\s+|require\s*\(\s*)['"]([^'"./][^'"]*)['"]"""
)
_PS_MODULE_RE = re.compile(r"""(?im)^\s*Import-Module\s+(?:-Name\s+)?([A-Za-z0-9_.-]+)""")


def compute_sha256(text: str) -> str:
    """Compute SHA-256 hex digest of normalized script text."""
    return exact_hash(text)


def extract_dependencies(content: str, language: Language) -> list[DepSpec]:
    """Extract third-party dependencies from script source."""
    names: list[str] = []
    seen: set[str] = set()

    if language == "python":
        try:
            tree = ast.parse(content)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top not in sys.stdlib_module_names and top not in seen:
                            seen.add(top)
                            names.append(top)
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    top = node.module.split(".")[0]
                    if top not in sys.stdlib_module_names and top not in seen:
                        seen.add(top)
                        names.append(top)
    elif language in ("javascript", "typescript"):
        for match in _JS_IMPORT_RE.finditer(content):
            pkg = match.group(1)
            top = "/".join(pkg.split("/")[:2]) if pkg.startswith("@") else pkg.split("/")[0]
            if not top.startswith("node:") and top not in seen:
                seen.add(top)
                names.append(top)
    elif language == "powershell":
        for match in _PS_MODULE_RE.finditer(content):
            mod = match.group(1)
            if mod not in seen:
                seen.add(mod)
                names.append(mod)

    return [DepSpec(name=n) for n in names]


def _find_exact_duplicate(conn: sqlite3.Connection, sha256: str) -> str | None:
    row = conn.execute(
        "SELECT script_id FROM versions WHERE sha256 = ? LIMIT 1", (sha256,)
    ).fetchone()
    return str(row["script_id"]) if row is not None else None


def _unique_slug(conn: sqlite3.Connection, collection: str, base_slug: str) -> str:
    candidate = base_slug
    idx = 2
    while (
        conn.execute(
            "SELECT 1 FROM scripts WHERE id = ?", (f"{collection}/{candidate}",)
        ).fetchone()
        is not None
    ):
        suffix = f"-{idx}"
        candidate = f"{base_slug[: 60 - len(suffix)].strip('-')}{suffix}"
        idx += 1
    return candidate


def _is_binary(raw: bytes) -> bool:
    if b"\x00" in raw:
        return True
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _build_synthetic_query_chunk(
    script_id: str,
    ver: int,
    synthetic_queries: list[str] | None,
    entities: list[str] | None,
) -> ChunkRecord | None:
    parts = [q.strip() for q in (synthetic_queries or []) if q.strip()]
    ent = [e.strip() for e in (entities or []) if e.strip()]
    if not parts and not ent:
        return None
    text = "\n".join(parts)
    if ent:
        text = f"{text}\nEntities: {', '.join(ent)}" if text else f"Entities: {', '.join(ent)}"
    return ChunkRecord(
        script_id=script_id,
        ver=ver,
        kind="synthetic_query",
        name="synthetic_queries",
        start_line=1,
        end_line=1,
        text=text,
    )


def _resolve_embedder(
    conn: sqlite3.Connection,
    config: Config,
    embedder: EmbeddingService | None,
    embed_vectors: bool | None,
) -> EmbeddingService | None:
    if not has_vec_table(conn):
        return None
    if embedder is not None:
        return embedder
    if embed_vectors is False:
        return None
    if embed_vectors is True:
        return EmbeddingService.for_config(config) if has_fastembed() else None
    if config.search_mode in ("vector", "hybrid", "hybrid+rerank") and has_fastembed():
        return EmbeddingService.for_config(config)
    return None


def save_script(
    conn: sqlite3.Connection,
    config: Config,
    *,
    path: str | Path,
    title: str,
    description: str,
    language: Language | None = None,
    collection: str | None = None,
    usage: str | None = None,
    params: list[str] | list[ParamSpec] | None = None,
    tags: list[str] | None = None,
    based_on: str | None = None,
    trust: str = "inbox",
    source: str | None = None,
    slug_override: str | None = None,
    synthetic_queries: list[str] | None = None,
    entities: list[str] | None = None,
    embedder: EmbeddingService | None = None,
    embed_vectors: bool | None = None,
) -> SaveResponse:
    """Ingest a script file into the library, scanning secrets, chunking, and embedding."""
    src_path = Path(path).expanduser().resolve()
    if not src_path.is_file():
        return SaveResponse(status="rejected", reason=f"File not found: {src_path}")

    raw = src_path.read_bytes()
    if _is_binary(raw):
        return SaveResponse(status="rejected", reason="Binary or non-UTF-8 files are rejected.")

    content = raw.decode("utf-8")
    line_count = len(content.splitlines())
    if line_count > config.max_save_lines:
        return SaveResponse(
            status="rejected",
            reason=f"Script exceeds {config.max_save_lines} lines ({line_count} lines).",
        )

    findings = scan_secrets(content)
    if findings:
        line_list = ", ".join(str(f.line) for f in findings)
        return SaveResponse(
            status="rejected",
            reason=f"Secrets detected at line(s): {line_list}. Remove secrets and use env vars.",
            findings=findings,
        )

    lang: Language = language if language is not None else detect_language(src_path)
    deps = extract_dependencies(content, lang)
    sha256 = compute_sha256(content)

    existing_id = _find_exact_duplicate(conn, sha256)
    if existing_id is not None:
        return SaveResponse(
            id=existing_id,
            status="duplicate",
            reason=f"Exact match already exists as {existing_id}.",
        )

    param_specs: list[ParamSpec] = []
    if params:
        for p in params:
            param_specs.append(p if isinstance(p, ParamSpec) else ParamSpec(name=str(p)))

    now = utc_now_iso()
    clean_desc = description.strip()[:300]
    ext = language_extension(lang)
    svc = _resolve_embedder(conn, config, embedder, embed_vectors)

    if based_on:
        parent_meta = fetch_script_meta(conn, based_on)
        if parent_meta is None:
            return SaveResponse(
                status="rejected",
                reason=f"based_on script not found: {based_on}",
            )
        new_ver = parent_meta.current_ver + 1
        target_dir = script_dir(config, parent_meta.collection, parent_meta.slug) / f"v{new_ver}"
        target_dir.mkdir(parents=True, exist_ok=True)
        dest_file = target_dir / f"script{ext}"
        shutil.copy2(src_path, dest_file)

        ver_obj = ScriptVersion(
            script_id=parent_meta.id,
            ver=new_ver,
            path=str(dest_file),
            sha256=sha256,
            lines=line_count,
            created_at=now,
            note=f"Saved from {src_path.name}",
        )
        parent_meta.current_ver = new_ver
        parent_meta.title = title.strip() or parent_meta.title
        parent_meta.description = clean_desc or parent_meta.description
        parent_meta.usage = usage or parent_meta.usage
        if param_specs:
            parent_meta.params = param_specs
        parent_meta.deps = deps
        if tags:
            parent_meta.tags = tags
        parent_meta.updated_at = now
        parent_meta.versions.append(ver_obj)

        upsert_script(conn, parent_meta)
        insert_version(conn, ver_obj)
        chunks = chunk_script(parent_meta, content)
        syn = _build_synthetic_query_chunk(
            parent_meta.id, new_ver, synthetic_queries, entities
        )
        if syn is not None:
            chunks.append(syn)
        vectors = svc.embed_texts([c.text for c in chunks], batch_size=32) if svc else None
        replace_chunks(conn, parent_meta.id, chunks, vectors=vectors)
        write_meta_mirror(config, parent_meta)
        log_event(
            conn,
            "save",
            agent=source or config.agent,
            script_id=parent_meta.id,
            payload={"status": "new_version", "ver": new_ver},
        )
        conn.commit()
        return SaveResponse(
            id=parent_meta.id,
            status="new_version",
            reason=f"Saved version v{new_ver} of {parent_meta.id}.",
        )

    coll = slugify(collection) if collection else "uncategorised"
    base_slug = slug_override or slugify(title or src_path.stem)
    slug = _unique_slug(conn, coll, base_slug)
    script_id = f"{coll}/{slug}"

    target_dir = script_dir(config, coll, slug) / "v1"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_file = target_dir / f"script{ext}"
    shutil.copy2(src_path, dest_file)

    ver_obj = ScriptVersion(
        script_id=script_id,
        ver=1,
        path=str(dest_file),
        sha256=sha256,
        lines=line_count,
        created_at=now,
    )
    valid_trust = trust if trust in ("inbox", "trusted", "deprecated", "broken") else "inbox"
    meta = ScriptMeta(
        id=script_id,
        collection=coll,
        slug=slug,
        title=title.strip() or src_path.stem,
        description=clean_desc or title.strip(),
        language=lang,
        usage=usage,
        params=param_specs,
        deps=deps,
        tags=tags or [],
        trust=valid_trust,  # type: ignore[arg-type]
        current_ver=1,
        source=source or config.agent,
        created_at=now,
        updated_at=now,
        versions=[ver_obj],
    )

    chunks = chunk_script(meta, content)
    syn = _build_synthetic_query_chunk(script_id, 1, synthetic_queries, entities)
    if syn is not None:
        chunks.append(syn)
    vectors = svc.embed_texts([c.text for c in chunks], batch_size=32) if svc else None

    near_match = find_near_duplicate(
        conn,
        content,
        lang,
        num_perm=MINHASH_NUM_PERM,
        threshold=MINHASH_LSH_THRESHOLD,
    )
    if near_match is None and vectors:
        near_match = find_semantic_duplicate(
            conn, vectors[0], lang, threshold=SEMANTIC_DUPE_THRESHOLD
        )
    if near_match is not None:
        meta.near_duplicate_of = near_match

    upsert_script(conn, meta)
    insert_version(conn, ver_obj)
    replace_chunks(conn, script_id, chunks, vectors=vectors)
    write_meta_mirror(config, meta)
    log_event(
        conn,
        "save",
        agent=source or config.agent,
        script_id=script_id,
        payload={"status": valid_trust, "near_duplicate_of": near_match},
    )
    conn.commit()

    reason = f"Saved new script as {script_id} ({valid_trust})."
    if near_match:
        reason += f" Near-duplicate candidate: {near_match}."
    return SaveResponse(id=script_id, status="inbox", reason=reason)


def _infer_title_and_desc(file_path: Path, content: str) -> tuple[str, str]:
    """Extract a sensible title and description from docstrings or leading comments."""
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    for ln in lines[:10]:
        if ln.startswith('"""') or ln.startswith("'''"):
            cleaned = ln.strip("\"' ")
            if cleaned:
                return cleaned[:80], cleaned[:300]
        if ln.startswith("#") and not ln.startswith("#!"):
            cleaned = ln.lstrip("# ").strip()
            if cleaned:
                return cleaned[:80], cleaned[:300]
        if ln.startswith("//"):
            cleaned = ln.lstrip("/ ").strip()
            if cleaned:
                return cleaned[:80], cleaned[:300]
    stem = file_path.stem.replace("_", " ").replace("-", " ").title()
    return stem, f"Script {file_path.name}"


def ingest_folder(
    conn: sqlite3.Connection,
    config: Config,
    folder: Path,
    *,
    trust: str = "inbox",
    source: str = "ingest-cli",
    embedder: EmbeddingService | None = None,
    embed_vectors: bool | None = None,
) -> list[SaveResponse]:
    """Bulk-ingest scripts from a folder, using manifest.json if present."""
    results: list[SaveResponse] = []
    manifest_path = folder / "manifest.json"
    manifest: dict[str, dict[str, object]] = {}
    if manifest_path.is_file():
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(raw_manifest, dict):
            manifest = raw_manifest

    for file_path in sorted(folder.rglob("*")):
        if not file_path.is_file() or file_path.name == "manifest.json":
            continue
        try:
            detect_language(file_path)
        except ValueError:
            continue

        rel = file_path.relative_to(folder).as_posix()
        entry = manifest.get(rel) or manifest.get(file_path.name) or {}
        content = file_path.read_text(encoding="utf-8", errors="replace")
        inferred_title, inferred_desc = _infer_title_and_desc(file_path, content)

        title = str(entry.get("title") or inferred_title)
        description = str(entry.get("description") or inferred_desc)
        collection = str(entry["collection"]) if entry.get("collection") else None
        usage = str(entry["usage"]) if entry.get("usage") else None
        raw_params = entry.get("params")
        params = [str(p) for p in raw_params] if isinstance(raw_params, list) else None
        raw_tags = entry.get("tags")
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else None
        slug_override = str(entry["slug"]) if entry.get("slug") else None

        res = save_script(
            conn,
            config,
            path=file_path,
            title=title,
            description=description,
            collection=collection,
            usage=usage,
            params=params,
            tags=tags,
            trust=trust,
            source=source,
            slug_override=slug_override,
            embedder=embedder,
            embed_vectors=embed_vectors,
        )
        results.append(res)
    return results


def reindex_library(
    conn: sqlite3.Connection,
    config: Config,
    *,
    embedder: EmbeddingService | None = None,
) -> int:
    """Re-chunk and re-index (FTS5 + optional vectors) all current script versions."""
    svc = _resolve_embedder(conn, config, embedder, embed_vectors=None)
    recreate_vec_table(conn, config.embed_model, config.embed_dims)

    rows = conn.execute(
        """
        SELECT s.id
        FROM scripts s
        ORDER BY s.id ASC
        """
    ).fetchall()
    count = 0
    for row in rows:
        meta = fetch_script_meta(conn, str(row["id"]))
        if meta is None:
            continue
        ver_obj = next((v for v in meta.versions if v.ver == meta.current_ver), None)
        if ver_obj is None or not Path(ver_obj.path).is_file():
            continue
        content = Path(ver_obj.path).read_text(encoding="utf-8", errors="replace")
        chunks = chunk_script(meta, content)
        vectors = svc.embed_texts([c.text for c in chunks], batch_size=32) if svc else None
        replace_chunks(conn, meta.id, chunks, vectors=vectors)
        count += 1
    conn.commit()
    return count


def rebuild_index_from_disk(
    config: Config,
    *,
    embedder: EmbeddingService | None = None,
) -> int:
    """Rebuild index.db from library/*/*/meta.json mirrors and version files on disk."""
    config.ensure_dirs()
    if config.db_path.exists():
        config.db_path.unlink()
    for suffix in ("-wal", "-shm"):
        side = Path(f"{config.db_path}{suffix}")
        if side.exists():
            side.unlink()

    conn = connect(config.db_path)
    try:
        init_schema(conn, embed_model=config.embed_model, embed_dims=config.embed_dims)
        svc = _resolve_embedder(conn, config, embedder, embed_vectors=None)
        count = 0
        for meta_file in sorted(config.library_dir.glob("*/*/meta.json")):
            meta = ScriptMeta.model_validate_json(meta_file.read_text(encoding="utf-8"))
            upsert_script(conn, meta)
            for ver_obj in meta.versions:
                insert_version(conn, ver_obj)
            cur_ver = next((v for v in meta.versions if v.ver == meta.current_ver), None)
            if cur_ver is not None and Path(cur_ver.path).is_file():
                content = Path(cur_ver.path).read_text(encoding="utf-8", errors="replace")
                chunks = chunk_script(meta, content)
                vectors = svc.embed_texts([c.text for c in chunks], batch_size=32) if svc else None
                replace_chunks(conn, meta.id, chunks, vectors=vectors)
            count += 1
        conn.commit()
        return count
    finally:
        conn.close()
