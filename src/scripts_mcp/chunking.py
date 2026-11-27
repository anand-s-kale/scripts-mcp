"""AST-based code chunking via tree-sitter with sliding-window fallback."""

from __future__ import annotations

from typing import Any

from tree_sitter_language_pack import get_parser

from scripts_mcp.models import ChunkKind, ChunkRecord, ScriptMeta

_TS_LANG_MAP: dict[str, str] = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "bash": "bash",
    "powershell": "powershell",
}

_FUNC_NODE_TYPES = frozenset(
    {
        "function_definition",
        "function_declaration",
        "method_definition",
        "function_statement",
    }
)
_CLASS_NODE_TYPES = frozenset(
    {
        "class_definition",
        "class_declaration",
    }
)


def build_summary_chunk(meta: ScriptMeta) -> ChunkRecord:
    """Build the canonical summary chunk for a script."""
    params_str = ", ".join(p.name for p in meta.params) if meta.params else "none"
    deps_str = ", ".join(f"{d.name}{d.version or ''}" for d in meta.deps) if meta.deps else "none"
    tags_str = ", ".join(meta.tags) if meta.tags else "none"
    text = (
        f"{meta.title}\n"
        f"{meta.description}\n"
        f"Language: {meta.language}\n"
        f"Usage: {meta.usage or 'none'}\n"
        f"Params: {params_str}\n"
        f"Deps: {deps_str}\n"
        f"Tags: {tags_str}"
    )
    return ChunkRecord(
        script_id=meta.id,
        ver=meta.current_ver,
        kind="summary",
        name=meta.title,
        start_line=1,
        end_line=1,
        text=text,
    )


def _node_text(node: Any, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _extract_name(node: Any, source_bytes: bytes) -> str:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return _node_text(name_node, source_bytes).strip()
    for child in node.children:
        if child.type in ("identifier", "name", "function_name", "word"):
            return _node_text(child, source_bytes).strip()
    return "anonymous"


def _extract_ts_chunks(
    meta: ScriptMeta, content: str, ts_lang: str
) -> list[ChunkRecord]:
    parser = get_parser(ts_lang)  # type: ignore[arg-type]
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    chunks: list[ChunkRecord] = []

    def _visit_top_level(node: Any) -> None:
        if node.type in ("decorated_definition", "export_statement", "statement_list"):
            for child in node.children:
                _visit_top_level(child)
            return

        if node.type in _FUNC_NODE_TYPES or node.type in _CLASS_NODE_TYPES:
            kind: ChunkKind = "class" if node.type in _CLASS_NODE_TYPES else "function"
            name = _extract_name(node, source_bytes)
            snippet_lines = _node_text(node, source_bytes).splitlines()[:31]
            chunks.append(
                ChunkRecord(
                    script_id=meta.id,
                    ver=meta.current_ver,
                    kind=kind,
                    name=name,
                    start_line=int(node.start_point[0]) + 1,
                    end_line=int(node.end_point[0]) + 1,
                    text=f"{name}\n" + "\n".join(snippet_lines),
                )
            )

    for child in tree.root_node.children:
        _visit_top_level(child)

    return chunks


def _window_chunks(
    meta: ScriptMeta, lines: list[str], window_size: int = 60, overlap: int = 10
) -> list[ChunkRecord]:
    chunks: list[ChunkRecord] = []
    step = max(1, window_size - overlap)
    total = len(lines)
    idx = 0
    win_num = 1
    while idx < total:
        end = min(total, idx + window_size)
        snippet = "\n".join(lines[idx:end])
        chunks.append(
            ChunkRecord(
                script_id=meta.id,
                ver=meta.current_ver,
                kind="window",
                name=f"window-{win_num}",
                start_line=idx + 1,
                end_line=end,
                text=snippet,
            )
        )
        if end >= total:
            break
        idx += step
        win_num += 1
    return chunks


def chunk_script(meta: ScriptMeta, content: str) -> list[ChunkRecord]:
    """Create summary chunk plus AST or sliding-window code chunks (if >= 40 lines)."""
    chunks: list[ChunkRecord] = [build_summary_chunk(meta)]
    lines = content.splitlines()
    if len(lines) < 40:
        return chunks

    ts_lang = _TS_LANG_MAP.get(meta.language)
    code_chunks: list[ChunkRecord] = []
    if ts_lang is not None:
        try:
            code_chunks = _extract_ts_chunks(meta, content, ts_lang)
        except Exception:
            code_chunks = []

    if not code_chunks:
        code_chunks = _window_chunks(meta, lines)

    chunks.extend(code_chunks)
    return chunks


def build_synthetic_query_chunk(meta: ScriptMeta) -> ChunkRecord | None:
    """Build the synthetic_query chunk from persisted synthetic_queries and entities."""
    parts = [q.strip() for q in meta.synthetic_queries if q.strip()]
    ent = [e.strip() for e in meta.entities if e.strip()]
    if not parts and not ent:
        return None
    text = "\n".join(parts)
    if ent:
        text = f"{text}\nEntities: {', '.join(ent)}" if text else f"Entities: {', '.join(ent)}"
    return ChunkRecord(
        script_id=meta.id,
        ver=meta.current_ver,
        kind="synthetic_query",
        name="synthetic_queries",
        start_line=1,
        end_line=1,
        text=text,
    )


def build_all_chunks(meta: ScriptMeta, content: str) -> list[ChunkRecord]:
    """Build summary, AST/window code chunks, and optional synthetic_query chunk."""
    chunks = chunk_script(meta, content)
    syn = build_synthetic_query_chunk(meta)
    if syn is not None:
        chunks.append(syn)
    return chunks
