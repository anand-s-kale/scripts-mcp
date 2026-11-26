"""Tests for AST-based tree-sitter chunking and sliding-window fallback."""

from __future__ import annotations

from scripts_mcp.chunking import chunk_script
from scripts_mcp.models import ScriptMeta, utc_now_iso


def _meta(language: str, script_id: str = "test/sample") -> ScriptMeta:
    now = utc_now_iso()
    return ScriptMeta(
        id=script_id,
        collection="test",
        slug="sample",
        title="Sample Script",
        description="Sample description",
        language=language,  # type: ignore[arg-type]
        created_at=now,
        updated_at=now,
    )


def test_short_script_under_40_lines_produces_summary_only() -> None:
    code = "\n".join(f"x_{i} = {i}" for i in range(20))
    chunks = chunk_script(_meta("python"), code)
    assert len(chunks) == 1
    assert chunks[0].kind == "summary"


def test_python_ast_chunking() -> None:
    body = "\n".join(f"    v_{i} = {i}" for i in range(20))
    code = (
        f"def alpha(x: int) -> int:\n{body}\n    return x\n\n"
        f"class Beta:\n    def method(self) -> None:\n{body}\n"
    )
    chunks = chunk_script(_meta("python"), code)
    kinds = [(c.kind, c.name) for c in chunks]
    assert ("summary", "Sample Script") in kinds
    assert ("function", "alpha") in kinds
    assert ("class", "Beta") in kinds


def test_js_and_powershell_ast_chunking() -> None:
    js_pad = "\n".join(f"  const a{i} = {i};" for i in range(40))
    js_code = f"export function fetchRows(url) {{\n{js_pad}\n  return [];\n}}\n"
    js_chunks = chunk_script(_meta("javascript"), js_code)
    assert any(c.kind == "function" and c.name == "fetchRows" for c in js_chunks)

    ps_pad = "\n".join(f"    $v{i} = {i}" for i in range(40))
    ps_code = f"function Get-DiskInfo {{\n{ps_pad}\n}}\n"
    ps_chunks = chunk_script(_meta("powershell"), ps_code)
    assert any(c.kind == "function" for c in ps_chunks)


def test_window_fallback_for_batch_or_no_functions() -> None:
    code = "\n".join(f"ECHO line {i}" for i in range(85))
    chunks = chunk_script(_meta("batch"), code)
    win_chunks = [c for c in chunks if c.kind == "window"]
    assert len(win_chunks) == 2
    assert win_chunks[0].start_line == 1
    assert win_chunks[0].end_line == 60
    assert win_chunks[1].start_line == 51
    assert win_chunks[1].end_line == 85
