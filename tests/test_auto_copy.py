"""find_script(dest_dir=...) auto-copies only confident, unambiguous, trusted matches."""

from __future__ import annotations

import json
from pathlib import Path

from scripts_mcp.config import Config
from scripts_mcp.db import connect, init_schema
from scripts_mcp.ingest import save_script
from scripts_mcp.models import FindResponse, SearchHit
from scripts_mcp.search import find_scripts
from scripts_mcp.server import create_server
from scripts_mcp.store import auto_copy_top_hit, report_script_outcome


def _extract_text(call_result: object) -> str:
    content = getattr(call_result, "content", [])
    return "".join(getattr(block, "text", "") for block in content)


def _hit(sid: str, score: float, trust: str = "trusted") -> SearchHit:
    return SearchHit(
        id=sid, title=sid, language="python", description="d", trust=trust,  # type: ignore[arg-type]
        success_rate=0.0, score=score, lines=3,
    )


def _setup(tmp_path: Path) -> tuple[Config, str]:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", agent="pytest")
    cfg.ensure_dirs()
    src = tmp_path / "merge.py"
    src.write_text("print('merge csv files')\n", encoding="utf-8")
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims, check_model=False)
    res = save_script(
        conn, cfg, path=str(src), title="Merge CSV files",
        description="Combine several csv files into one csv file.", collection="csv-data",
        usage="python merge.py", synthetic_queries=["merge csv files together"],
    )
    assert res.id
    report_script_outcome(conn, cfg, res.id, worked=True)
    conn.close()
    return cfg, res.id


async def test_find_script_auto_copies_trusted_top_hit(tmp_path: Path) -> None:
    cfg, sid = _setup(tmp_path)
    mcp = create_server(cfg)
    dest = tmp_path / "proj"
    out = json.loads(
        _extract_text(
            await mcp.call_tool(
                "find_script", {"task": "merge csv files", "dest_dir": str(dest)}
            )
        )
    )
    assert out["hits"][0]["id"] == sid
    assert out["copied_id"] == sid
    assert Path(out["copied"]["path"]).is_file()

    # second call: file exists -> find still succeeds, reports copy_error, no overwrite
    out2 = json.loads(
        _extract_text(
            await mcp.call_tool(
                "find_script", {"task": "merge csv files", "dest_dir": str(dest)}
            )
        )
    )
    assert out2["hits"] and "copy_error" in out2 and "copied" not in out2


async def test_find_script_without_dest_dir_is_unchanged(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path)
    mcp = create_server(cfg)
    out = json.loads(_extract_text(await mcp.call_tool("find_script", {"task": "merge csv"})))
    assert "copied" not in out and "copied_id" not in out and "copy_error" not in out


def test_guards_skip_untrusted_low_score_and_ambiguous(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path)
    conn = connect(cfg.db_path)
    dest = tmp_path / "d"
    cases = [
        [_hit("a/x", 0.9, trust="inbox")],  # untrusted
        [_hit("a/x", 0.5)],  # below auto_copy_min_score
        [_hit("a/x", 0.8), _hit("a/y", 0.75)],  # ambiguous: margin < 0.1
    ]
    for hits in cases:
        res = FindResponse(hits=hits, hint="h")
        assert auto_copy_top_hit(conn, cfg, res, dest) == res
    assert not dest.exists()
    # non-agent modes never auto-copy
    res = FindResponse(hits=[_hit("a/x", 0.99)], hint="h", mode="hybrid+rerank")
    assert auto_copy_top_hit(conn, cfg, res, dest) == res
    conn.close()


def test_find_scripts_core_still_has_no_copy_fields(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path)
    conn = connect(cfg.db_path)
    res = find_scripts(conn, cfg, "merge csv files")
    assert res.copied is None and res.copied_id is None
    conn.close()
