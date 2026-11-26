"""Tests for the MCPServer tools, compact JSON replies, and docstring token budget."""

from __future__ import annotations

import json
from pathlib import Path

from scripts_mcp.config import Config
from scripts_mcp.server import create_server


def _extract_text(call_result: object) -> str:
    content = getattr(call_result, "content", [])
    return "".join(getattr(block, "text", "") for block in content)


async def test_mcp_server_round_trip_and_token_budget(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", agent="pytest")
    mcp = create_server(cfg)

    tools = await mcp.list_tools()
    assert {t.name for t in tools} == {
        "find_script",
        "get_script",
        "copy_script",
        "save_script",
        "report",
        "list_collections",
    }

    # All six docstrings combined must stay well under ~400 tokens (~1,600 chars)
    total_chars = sum(len(t.description or "") for t in tools)
    assert total_chars < 1400, f"Tool descriptions too long: {total_chars} chars"

    src = tmp_path / "hello.py"
    src.write_text("\n".join([f"print({i})" for i in range(420)]), encoding="utf-8")

    save_res = json.loads(
        _extract_text(
            await mcp.call_tool(
                "save_script",
                {
                    "path": str(src),
                    "title": "Print numbers",
                    "description": "Prints 420 numbers to stdout.",
                    "collection": "misc",
                    "usage": "python script.py",
                },
            )
        )
    )
    assert save_res["status"] == "inbox"
    script_id = save_res["id"]

    rep_res = json.loads(
        _extract_text(await mcp.call_tool("report", {"id": script_id, "worked": True}))
    )
    assert rep_res["trust"] == "trusted"

    find_raw = _extract_text(await mcp.call_tool("find_script", {"task": "print numbers"}))
    assert "\n" not in find_raw  # compact JSON
    find_res = json.loads(find_raw)
    assert find_res["hits"][0]["id"] == script_id
    assert "code" not in find_res["hits"][0]

    # get_script omits code by default, caps code at 400 lines when requested
    get_no_code = json.loads(_extract_text(await mcp.call_tool("get_script", {"id": script_id})))
    assert "code" not in get_no_code

    get_with_code = json.loads(
        _extract_text(
            await mcp.call_tool("get_script", {"id": script_id, "include_code": True})
        )
    )
    assert "truncated at 400 lines" in get_with_code["code"]

    # copy_script
    dest = tmp_path / "proj"
    copy_res = json.loads(
        _extract_text(
            await mcp.call_tool("copy_script", {"id": script_id, "dest_dir": str(dest)})
        )
    )
    assert Path(copy_res["path"]).is_file()

    cols = json.loads(_extract_text(await mcp.call_tool("list_collections", {})))
    assert cols == [{"collection": "misc", "count": 1}]
