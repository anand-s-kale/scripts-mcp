"""Tests for Phase 4 nightly curator (all LLM calls mocked)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts_mcp.config import Config
from scripts_mcp.curator.describe import ingest_inbox
from scripts_mcp.curator.generalise import UnionFind, find_duplicate_groups, generalise_scripts
from scripts_mcp.curator.llm import CuratorLLM
from scripts_mcp.curator.run import (
    CuratorLockError,
    accept_proposal,
    backup_database,
    list_proposals,
    reject_proposal,
    run_curator,
)
from scripts_mcp.curator.schedule import build_schtasks_create_cmd, build_schtasks_delete_cmd
from scripts_mcp.db import connect, fetch_script_meta, init_schema, resolve_alias
from scripts_mcp.ingest import save_script
from scripts_mcp.search import find_scripts


class FakeCuratorLLM(CuratorLLM):
    """Mocked CuratorLLM returning queued raw JSON responses."""

    def __init__(self, responses: list[str]) -> None:
        super().__init__(model="mock-qwen")
        self._responses = list(responses)

    def raw_json_chat(self, prompt: str) -> str:
        return self._responses.pop(0) if self._responses else "{}"


def test_llm_retry_on_invalid_json_and_skip_on_second_failure() -> None:
    from pydantic import BaseModel

    class Out(BaseModel):
        ok: bool

    llm_ok = FakeCuratorLLM(["not json", '{"ok": true}'])
    res = llm_ok.complete_json("hi", Out)
    assert res is not None and res.ok is True

    llm_bad = FakeCuratorLLM(["bad1", "bad2"])
    assert llm_bad.complete_json("hi", Out) is None


def test_inbox_secret_rejected_and_synthetic_query_indexed(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    # Bad inbox item with secret -> moved to inbox/_rejected/
    bad_dir = cfg.inbox_dir / "deadbeef0001"
    bad_dir.mkdir(parents=True)
    (bad_dir / "script.py").write_text(
        "key = '" + "sk-" + "a" * 24 + "'\n", encoding="utf-8"
    )

    # Good inbox item -> described + synthetic_query chunk indexed
    good_dir = cfg.inbox_dir / "deadbeef0002"
    good_dir.mkdir(parents=True)
    (good_dir / "script.py").write_text("print('exporting spreadsheet')\n", encoding="utf-8")

    llm = FakeCuratorLLM(
        [
            json.dumps(
                {
                    "title": "Spreadsheet Exporter",
                    "description": "Exports tabular records.",
                    "usage": "python script.py",
                    "params": [],
                    "tags": ["spreadsheet"],
                    "collection": "excel",
                    "synthetic_queries": [
                        "convert dictionary list to xlsx workbook",
                        "generate formatted microsoft spreadsheet",
                    ],
                    "entities": ["openpyxl", "xlsx"],
                }
            )
        ]
    )

    rep = ingest_inbox(conn, cfg, llm)
    assert "deadbeef0001" in rep["rejected"]
    assert (cfg.inbox_dir / "_rejected" / "deadbeef0001").is_dir()
    assert rep["ingested"] == ["excel/spreadsheet-exporter"]

    # Synthetic query chunk makes paraphrased search hit
    search_res = find_scripts(
        conn,
        cfg,
        "convert dictionary list to xlsx workbook",
        include_inbox=True,
        mode="hybrid",
    )
    assert search_res.hits
    assert search_res.hits[0].id == "excel/spreadsheet-exporter"
    conn.close()


def test_union_find_merge_proposal_and_accept(tmp_path: Path) -> None:
    uf = UnionFind(["a", "b", "c"])
    uf.union("a", "b")
    assert uf.groups() == [["a", "b"]]

    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    code = "\n".join(
        [
            "def run(items):",
            "    out = []",
            "    for x in items:",
            "        out.append(x.strip())",
            "    return out",
        ]
    )
    p1 = tmp_path / "a.py"
    p2 = tmp_path / "b.py"
    p1.write_text(code, encoding="utf-8")
    p2.write_text(code + "\n# extra comment\n", encoding="utf-8")

    save_script(
        conn, cfg, path=p1, title="Trim A", description="Trim whitespace",
        collection="csv-data", trust="trusted",
    )
    save_script(
        conn, cfg, path=p2, title="Trim B", description="Trim whitespace",
        collection="csv-data", trust="inbox",
    )

    props = find_duplicate_groups(conn, cfg)
    assert len(props) == 1
    listed = list_proposals(cfg)
    assert len(listed) == 1

    accept_proposal(conn, cfg, str(listed[0]["id"]))
    assert resolve_alias(conn, "csv-data/trim-b") == "csv-data/trim-a"
    conn.close()


def test_generalise_auto_accept_and_failure_leaves_proposal(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    orig = tmp_path / "greet.py"
    orig.write_text(
        '"""Greet."""\n\n\ndef main() -> None:\n    print("Hello Anand")\n\n\n'
        'if __name__ == "__main__":\n    main()\n',
        encoding="utf-8",
    )
    save_script(
        conn, cfg, path=orig, title="Greet", description="Prints greeting",
        collection="misc", trust="trusted",
    )

    good_code = (
        '"""Greet."""\n\nimport argparse\n\n\n'
        'def main() -> None:\n'
        '    parser = argparse.ArgumentParser(description="Greet")\n'
        '    parser.add_argument("--name", default="Anand")\n'
        '    args = parser.parse_args()\n'
        '    print(f"Hello {args.name}")\n\n\n'
        'if __name__ == "__main__":\n    main()\n'
    )
    payload = json.dumps({"changed": True, "code": good_code, "summary": "Add --name"})
    llm = FakeCuratorLLM([payload])
    res = generalise_scripts(conn, cfg, llm)
    assert res["auto_accepted"] == ["misc/greet"]

    # P3: the validated generalisation is stored as v2 but stays pending owner approval;
    # the trusted v1 is still what agents are served.
    meta = fetch_script_meta(conn, "misc/greet")
    assert meta is not None and meta.current_ver == 1
    assert meta.pending is not None and meta.pending.ver == 2
    assert "Hello Anand" in Path(meta.versions[0].path).read_text(encoding="utf-8")

    # Broken candidate should NOT auto-accept; it should write a pending proposal
    bad_llm = FakeCuratorLLM(
        [json.dumps({"changed": True, "code": "def broken(:\n", "summary": "Bad syntax"})]
    )
    res2 = generalise_scripts(conn, cfg, bad_llm)
    assert res2["proposed"] == ["misc/greet"]
    assert any(p["kind"] == "generalise" for p in list_proposals(cfg))
    conn.close()


def test_lock_backup_rotation_dry_run_and_schedule(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)
    conn.close()

    # Backup rotation keeps at most 14
    for i in range(16):
        (cfg.backups_dir / f"index-202601{i:02d}.db").write_bytes(b"db")
    backup_database(cfg, keep=14)
    assert len(list(cfg.backups_dir.glob("index-*.db"))) == 14

    # Dry-run mutates nothing
    dry = run_curator(cfg, step="report", dry_run=True, llm=FakeCuratorLLM([]))
    assert dry["dry_run"] is True
    assert not list(cfg.logs_dir.glob("curator-*.md"))

    # Lock file blocks concurrent runs
    (cfg.state_dir / "curator.lock").write_text("locked", encoding="utf-8")
    with pytest.raises(CuratorLockError):
        run_curator(cfg, step="health", llm=FakeCuratorLLM([]))

    create_cmd = build_schtasks_create_cmd(Path("C:/tools/scripts-mcp.exe"))
    assert "/Create" in create_cmd and "02:00" in create_cmd
    assert "/Delete" in build_schtasks_delete_cmd()

    # P1: proposal traversal must raise ValueError
    conn2 = connect(cfg.db_path)
    with pytest.raises(ValueError):
        accept_proposal(conn2, cfg, "..")
    with pytest.raises(ValueError):
        reject_proposal(cfg, "..")
    conn2.close()
