"""Tests for Graphify-style Agent-First intelligence (zero local ML models)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from scripts_mcp.config import Config
from scripts_mcp.curator.llm import (
    CLIAgentCuratorLLM,
    create_curator_llm,
    extract_json_payload,
)
from scripts_mcp.curator.tasks import apply_curation_results, export_curation_tasks
from scripts_mcp.db import connect, init_schema
from scripts_mcp.ingest import ingest_folder, save_script
from scripts_mcp.search import find_scripts


def test_agent_mode_synthetic_queries_and_catalog_fallback(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)

    fixtures_dir = Path(__file__).parent / "fixtures" / "scripts"
    ingest_folder(conn, cfg, fixtures_dir, trust="trusted", source="fixtures")

    # Zero-keyword-overlap query triggers compact catalog fallback in agent mode
    res = find_scripts(
        conn,
        cfg,
        "tally quarterly accounting balance",
        top_k=3,
    )
    assert res.mode == "agent"
    assert res.hits == []
    assert res.catalog
    assert any(entry.id == "excel/make-report" for entry in res.catalog)
    assert "catalog" in res.hint

    # Saving with agent-supplied synthetic_queries enables instant paraphrased retrieval
    custom = tmp_path / "sync_drive.py"
    custom.write_text("print('syncing')\n", encoding="utf-8")
    save_res = save_script(
        conn,
        cfg,
        path=custom,
        title="Sync Cloud Folder",
        description="Uploads local backup folder.",
        collection="files-folders",
        trust="trusted",
        synthetic_queries=["mirror backup directory to remote cloud storage"],
        entities=["rclone", "backup"],
    )
    assert save_res.id == "files-folders/sync-cloud-folder"

    syn_res = find_scripts(conn, cfg, "mirror backup directory remote storage")
    assert syn_res.hits
    assert syn_res.hits[0].id == "files-folders/sync-cloud-folder"
    conn.close()


def test_extract_json_payload_handles_fences_and_claude_envelope() -> None:
    raw_fenced = 'Sure, here is the JSON:\n```json\n{"ok": true, "n": 1}\n```'
    assert json.loads(extract_json_payload(raw_fenced)) == {"ok": True, "n": 1}

    claude_env = json.dumps(
        {"type": "result", "result": '```json\n{"collection": "excel"}\n```'}
    )
    assert json.loads(extract_json_payload(claude_env)) == {"collection": "excel"}


def test_cli_agent_curator_llm_and_backend_selection(tmp_path: Path) -> None:
    from pydantic import BaseModel

    class SimpleOut(BaseModel):
        collection: str

    for backend in ("claude", "agy", "codex", "gemini"):
        llm = CLIAgentCuratorLLM(backend)
        with patch("scripts_mcp.curator.llm.subprocess.run") as mock_run:
            mock_run.side_effect = [
                subprocess.CompletedProcess(["cli"], 0, stdout="not json", stderr=""),
                subprocess.CompletedProcess(
                    ["cli"], 0, stdout='{"collection": "excel"}', stderr=""
                ),
            ]
            out = llm.complete_json("classify", SimpleOut)
            assert out is not None and out.collection == "excel"
            assert mock_run.call_count == 2

    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    none_llm, none_name = create_curator_llm(cfg, backend="none")
    assert none_llm is None and none_name == "none"

    cli_llm, cli_name = create_curator_llm(cfg, backend="claude")
    assert isinstance(cli_llm, CLIAgentCuratorLLM) and cli_name == "claude"


def test_export_and_apply_curation_tasks_end_to_end(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)

    # Seed secret inbox item (must be quarantined) + valid inbox item
    bad_dir = cfg.inbox_dir / "bad001"
    bad_dir.mkdir(parents=True)
    (bad_dir / "leak.py").write_text("tok = '" + "sk-" + "x" * 24 + "'\n", encoding="utf-8")

    good_dir = cfg.inbox_dir / "good001"
    good_dir.mkdir(parents=True)
    (good_dir / "hello.py").write_text("print('hi')\n", encoding="utf-8")

    # Seed trusted script for generalisation
    greet = tmp_path / "greet.py"
    greet.write_text(
        'def main() -> None:\n    print("Hello Anand")\n\nif __name__ == "__main__":\n    main()\n',
        encoding="utf-8",
    )
    save_script(
        conn,
        cfg,
        path=greet,
        title="Greet",
        description="Prints greeting.",
        collection="misc",
        trust="trusted",
    )

    tasks = export_curation_tasks(conn, cfg)
    assert "bad001" in tasks["rejected_inbox"]
    assert (cfg.inbox_dir / "_rejected" / "bad001").is_dir()
    assert [it["item_id"] for it in tasks["inbox"]] == ["good001"]
    assert any(g["script_id"] == "misc/greet" for g in tasks["generalise"])

    gen_code = (
        '"""Greet."""\n\nimport argparse\n\n\n'
        'def main() -> None:\n'
        '    parser = argparse.ArgumentParser(description="Greet")\n'
        '    parser.add_argument("--name", default="Anand")\n'
        '    args = parser.parse_args()\n'
        '    print(f"Hello {args.name}")\n\n\n'
        'if __name__ == "__main__":\n    main()\n'
    )
    applied = apply_curation_results(
        conn,
        cfg,
        {
            "inbox": {
                "good001": {
                    "title": "Simple Printer",
                    "description": "Prints a greeting.",
                    "collection": "misc",
                    "synthetic_queries": ["print greeting message"],
                    "entities": ["stdout"],
                }
            },
            "generalise": {
                "misc/greet": {
                    "changed": True,
                    "code": gen_code,
                    "summary": "Parameterize --name",
                }
            },
        },
    )
    assert applied["ingested"] == ["misc/simple-printer"]
    assert applied["generalise"]["auto_accepted"] == ["misc/greet"]
    conn.close()
