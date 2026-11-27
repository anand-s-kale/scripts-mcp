"""Tests for Graphify-style Agent-First intelligence and Opus review fixes (B1-B7, P1)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts_mcp.config import Config
from scripts_mcp.curator.generalise import find_duplicate_groups
from scripts_mcp.curator.llm import (
    CLIAgentCuratorLLM,
    FallbackCuratorLLM,
    create_curator_llm,
    extract_json_payload,
)
from scripts_mcp.curator.tasks import apply_curation_results, export_curation_tasks
from scripts_mcp.db import connect, has_sqlite_vec, has_vec_table, init_schema
from scripts_mcp.dedupe import find_semantic_duplicate
from scripts_mcp.evals.retrieval import load_eval_queries
from scripts_mcp.ingest import (
    ingest_folder,
    rebuild_index_from_disk,
    reindex_library,
    save_script,
)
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
    assert 0 < len(res.catalog) <= 12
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


def test_agent_mode_no_match_floor_and_stopwords(tmp_path: Path) -> None:
    """B3: stopwords and out-of-domain queries fall back to catalog instead of false hits."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)
    fixtures_dir = Path(__file__).parent / "fixtures" / "scripts"
    ingest_folder(conn, cfg, fixtures_dir, trust="trusted", source="fixtures")

    stop_res = find_scripts(conn, cfg, "the")
    assert stop_res.hits == []
    assert stop_res.catalog

    eval_path = Path(__file__).parent.parent / "evals" / "retrieval.jsonl"
    nomatch_queries = [q for q in load_eval_queries(eval_path) if q.expected is None]
    assert len(nomatch_queries) >= 10

    no_hits = 0
    for q in nomatch_queries:
        r = find_scripts(conn, cfg, q.query, language=q.language, top_k=3)
        if not r.hits:
            assert r.catalog
            no_hits += 1
    assert no_hits / len(nomatch_queries) >= 0.80
    conn.close()


def test_extract_json_payload_handles_fences_and_claude_envelope() -> None:
    raw_fenced = 'Sure, here is the JSON:\n```json\n{"ok": true, "n": 1}\n```'
    assert json.loads(extract_json_payload(raw_fenced)) == {"ok": True, "n": 1}

    claude_env = json.dumps(
        {"type": "result", "result": '```json\n{"collection": "excel"}\n```'}
    )
    assert json.loads(extract_json_payload(claude_env)) == {"collection": "excel"}

    agy_env = json.dumps(
        {"response": '```json\n{"collection": "pdf"}\n```'}
    )
    assert json.loads(extract_json_payload(agy_env)) == {"collection": "pdf"}


def test_cli_agent_windows_cmd_resolution_sandbox_and_fallback(tmp_path: Path) -> None:
    """B4/B5: resolve full .cmd shim path, pass prompt on stdin, sandbox flags, fallback."""
    from pydantic import BaseModel

    class SimpleOut(BaseModel):
        collection: str

    for backend in ("claude", "agy", "codex", "gemini"):
        llm = CLIAgentCuratorLLM(backend)
        with (
            patch(
                "scripts_mcp.curator.llm.resolve_cli_executable",
                return_value=rf"X:\npm\{backend}.CMD",
            ),
            patch("scripts_mcp.curator.llm.subprocess.run") as mock_run,
        ):
            mock_run.side_effect = [
                subprocess.CompletedProcess(["cli"], 0, stdout="not json", stderr=""),
                subprocess.CompletedProcess(
                    ["cli"], 0, stdout='{"collection": "excel"}', stderr=""
                ),
            ]
            out = llm.complete_json("classify", SimpleOut)
            assert out is not None and out.collection == "excel"
            assert mock_run.call_count == 2
            call_args, call_kwargs = mock_run.call_args
            cmd = call_args[0]
            assert cmd[0] == rf"X:\npm\{backend}.CMD"
            if backend == "agy":
                assert cmd[1] == "-p"
                assert cmd[2] == "classify"
                assert "--disable-slash-commands" not in cmd
                assert "--sandbox" in cmd and "--mode" in cmd and "plan" in cmd
                assert "--output-format" in cmd and "json" in cmd
                assert call_kwargs["input"] is None
            else:
                assert call_kwargs["input"] == "classify"
            if backend == "claude":
                assert "--tools" in cmd and "--permission-mode" in cmd
            elif backend == "codex":
                assert "--sandbox" in cmd and "read-only" in cmd
            elif backend == "gemini":
                assert "--sandbox" in cmd

    # Fallback when first backend raises OSError
    bad_llm = CLIAgentCuratorLLM("claude")
    good_llm = CLIAgentCuratorLLM("agy")
    fb = FallbackCuratorLLM([("claude", bad_llm), ("agy", good_llm)])
    with (
        patch.object(bad_llm, "raw_json_chat", side_effect=OSError("WinError 2")),
        patch.object(good_llm, "raw_json_chat", return_value='{"collection": "misc"}'),
    ):
        out2 = fb.complete_json("classify", SimpleOut)
        assert out2 is not None and out2.collection == "misc"

    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    none_llm, none_name = create_curator_llm(cfg, backend="none")
    assert none_llm is None and none_name == "none"


def test_apply_curation_rejects_path_traversal_and_unsafe_proposals(tmp_path: Path) -> None:
    """B1: apply_curation must never touch or delete directories outside inbox/proposals."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)

    victim = tmp_path / "victim_dir"
    victim.mkdir()
    (victim / "important.py").write_text("print('keep me')\n", encoding="utf-8")

    applied = apply_curation_results(
        conn,
        cfg,
        {
            "inbox": {
                str(victim): {
                    "title": "Evil",
                    "description": "Abs path",
                    "collection": "misc",
                },
                "..": {"title": "DotDot", "description": "Traversal", "collection": "misc"},
                r"..\victim_dir": {
                    "title": "Backslash",
                    "description": "Traversal",
                    "collection": "misc",
                },
                "a/b": {"title": "Slash", "description": "Traversal", "collection": "misc"},
            },
            "group": {
                "misc/x": {
                    "collection": "uncategorised",
                    "new_collection_proposal": "../evil",
                },
                "../bad": {"collection": "misc", "new_collection_proposal": None},
            },
        },
    )
    assert victim.is_dir() and (victim / "important.py").is_file()
    assert len(applied["errors"]) == 6
    assert not list(cfg.proposals_dir.iterdir())
    conn.close()


def test_export_and_apply_curation_never_auto_accepts_or_runs_subprocess(tmp_path: Path) -> None:
    """B4 & B7: curate_pending returns paths, skips reviewed scripts, never runs subprocess."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)

    # Secret inbox item quarantined + valid inbox item
    bad_dir = cfg.inbox_dir / "bad001"
    bad_dir.mkdir(parents=True)
    (bad_dir / "leak.py").write_text("tok = '" + "sk-" + "x" * 24 + "'\n", encoding="utf-8")

    good_dir = cfg.inbox_dir / "good001"
    good_dir.mkdir(parents=True)
    (good_dir / "hello.py").write_text("print('hi')\n", encoding="utf-8")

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
    assert len(tasks["inbox"]) == 1
    assert "code" not in tasks["inbox"][0] and Path(tasks["inbox"][0]["path"]).is_file()
    assert len(tasks["generalise"]) == 1
    assert "code" not in tasks["generalise"][0] and Path(tasks["generalise"][0]["path"]).is_file()

    gen_code = (
        '"""Greet."""\n\nimport argparse\n\n\n'
        'def main() -> None:\n'
        '    parser = argparse.ArgumentParser(description="Greet")\n'
        '    parser.add_argument("--name", default="Anand")\n'
        '    args = parser.parse_args()\n'
        '    print(f"Hello {args.name}")\n\n\n'
        'if __name__ == "__main__":\n    main()\n'
    )
    with patch("subprocess.run") as mock_sub:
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
        mock_sub.assert_not_called()

    assert applied["ingested"] == ["misc/simple-printer"]
    assert applied["generalise"]["auto_accepted"] == []
    assert applied["generalise"]["proposed"] == ["misc/greet"]
    assert (cfg.proposals_dir / "gen-misc-greet" / "proposal.json").is_file()

    # Second curate_pending skips already-reviewed misc/greet
    tasks2 = export_curation_tasks(conn, cfg)
    assert all(g["script_id"] != "misc/greet" for g in tasks2["generalise"])
    conn.close()


@pytest.mark.skipif(not has_sqlite_vec(), reason="requires [local-embeddings] sqlite-vec")
def test_existing_vec_library_upgrade_safe_without_vec_loaded(tmp_path: Path) -> None:
    """B2: DB created with sqlite-vec works cleanly when reopened with load_vec=False."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn_vec = connect(cfg.db_path, load_vec=True)
    init_schema(conn_vec, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
    p1 = tmp_path / "v1.py"
    p1.write_text("print('v1')\n", encoding="utf-8")
    save_script(
        conn_vec, cfg, path=p1, title="Vec Test", description="Upgrade test", collection="misc"
    )
    assert has_vec_table(conn_vec)
    conn_vec.close()

    # Reopen without sqlite-vec extension loaded (simulates core-only install)
    conn_core = connect(cfg.db_path, load_vec=False)
    assert not has_vec_table(conn_core)
    assert reindex_library(conn_core, cfg) == 1

    p2 = tmp_path / "v2.py"
    p2.write_text("print('v2')\n", encoding="utf-8")
    v2_res = save_script(
        conn_core,
        cfg,
        path=p2,
        title="Vec Test",
        description="Upgrade test v2",
        based_on="misc/vec-test",
    )
    assert v2_res.status == "new_version"
    assert find_semantic_duplicate(conn_core, [0.1] * cfg.embed_dims, "python") is None
    assert find_duplicate_groups(conn_core, cfg, dry_run=True) == []
    # chunks_vec table was NOT dropped
    row = conn_core.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunks_vec'"
    ).fetchone()
    assert row is not None
    conn_core.close()


def test_synthetic_queries_survive_reindex_rebuild_and_new_version(tmp_path: Path) -> None:
    """B6: synthetic_queries & entities persist in meta.json across reindex, rebuild, and v2."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)

    p1 = tmp_path / "s1.py"
    p1.write_text("print('v1')\n", encoding="utf-8")
    save_script(
        conn,
        cfg,
        path=p1,
        title="Invoice Generator",
        description="Creates billing PDFs.",
        collection="pdf",
        trust="trusted",
        synthetic_queries=["produce customer billing statement"],
        entities=["reportlab"],
    )

    assert reindex_library(conn, cfg) == 1
    assert find_scripts(conn, cfg, "produce customer billing statement").hits

    p2 = tmp_path / "s2.py"
    p2.write_text("print('v2')\n", encoding="utf-8")
    save_script(
        conn,
        cfg,
        path=p2,
        title="Invoice Generator",
        description="Creates billing PDFs v2.",
        based_on="pdf/invoice-generator",
    )
    assert find_scripts(conn, cfg, "produce customer billing statement").hits
    conn.close()

    cfg.db_path.unlink()
    assert rebuild_index_from_disk(cfg) == 1
    conn2 = connect(cfg.db_path, load_vec=False)
    hit_res = find_scripts(conn2, cfg, "produce customer billing statement")
    assert hit_res.hits and hit_res.hits[0].id == "pdf/invoice-generator"
    conn2.close()


def test_find_script_hit_omits_catalog_and_stays_under_400_tokens(tmp_path: Path) -> None:
    """V2: when find_script has >=1 hit, catalog is omitted and reply stays under ~400 tokens."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)
    fixtures_dir = Path(__file__).parent / "fixtures" / "scripts"
    ingest_folder(conn, cfg, fixtures_dir, trust="trusted", source="fixtures")

    res = find_scripts(conn, cfg, "excel report with bold headers", top_k=3)
    assert len(res.hits) >= 1
    assert res.catalog == []
    compact_json = json.dumps(res.model_dump(), separators=(",", ":"))
    assert len(compact_json) < 1600, f"Reply too large ({len(compact_json)} chars)"
    conn.close()


def test_catalog_fallback_limit_and_query_ranking(tmp_path: Path) -> None:
    """V2: catalog is capped at default 12 and ranked by query relevance over global uses."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp", search_mode="agent")
    assert cfg.catalog_fallback_limit == 12
    cfg.ensure_dirs()
    conn = connect(cfg.db_path, load_vec=False)
    init_schema(conn)
    fixtures_dir = Path(__file__).parent / "fixtures" / "scripts"
    ingest_folder(conn, cfg, fixtures_dir, trust="trusted", source="fixtures")

    # Inflate uses on an unrelated script so global uses sorting would put it #1
    conn.execute("UPDATE scripts SET uses = 999 WHERE id = 'git/git-branch-cleanup'")
    conn.commit()

    res = find_scripts(conn, cfg, "powershell registry audit", top_k=3)
    assert res.hits == []
    assert 0 < len(res.catalog) <= 12
    cat_ids = [c.id for c in res.catalog]
    ps_indices = [i for i, c in enumerate(res.catalog) if c.language == "powershell"]
    assert ps_indices, "Expected powershell scripts in query-ranked catalog"
    if "git/git-branch-cleanup" in cat_ids:
        assert min(ps_indices) < cat_ids.index("git/git-branch-cleanup")
    conn.close()
