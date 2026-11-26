"""Tests for store, ingest, FTS5 search, copy, report, and bulk fixture loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts_mcp.config import Config
from scripts_mcp.db import connect, init_schema
from scripts_mcp.ingest import ingest_folder, save_script
from scripts_mcp.search import find_scripts
from scripts_mcp.store import copy_script_to_dir, get_script_details, report_script_outcome


def _make_cfg(tmp_path: Path) -> Config:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    return cfg


def test_save_find_copy_report_round_trip(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    conn = connect(cfg.db_path)
    init_schema(conn)

    src = tmp_path / "make_excel.py"
    src.write_text(
        "import openpyxl\nprint('hello excel')\n",
        encoding="utf-8",
    )

    saved = save_script(
        conn,
        cfg,
        path=src,
        title="Make Excel Report",
        description="Build an Excel spreadsheet using openpyxl.",
        collection="excel",
        usage="python script.py --out out.xlsx",
        params=["--out"],
        tags=["excel", "openpyxl"],
    )
    assert saved.status == "inbox"
    assert saved.id == "excel/make-excel-report"

    # Hidden from default search while in inbox
    res_default = find_scripts(conn, cfg, "excel openpyxl")
    assert res_default.hits == []

    # Visible when include_inbox=True
    res_inbox = find_scripts(conn, cfg, "excel openpyxl", include_inbox=True)
    assert len(res_inbox.hits) == 1
    assert res_inbox.hits[0].id == "excel/make-excel-report"

    # Copy to project dir
    proj = tmp_path / "project"
    copied = copy_script_to_dir(conn, cfg, saved.id, proj)
    assert Path(copied.path).is_file()
    assert copied.deps == ["openpyxl"]

    # Refuses overwrite by default
    with pytest.raises(FileExistsError):
        copy_script_to_dir(conn, cfg, saved.id, proj)

    # Refuses copying inside library data_dir
    with pytest.raises(ValueError):
        copy_script_to_dir(conn, cfg, saved.id, cfg.library_dir / "bad")

    # Report worked=True promotes inbox -> trusted
    rep = report_script_outcome(conn, cfg, saved.id, worked=True)
    assert rep["trust"] == "trusted"

    # Now visible in default search
    res_trusted = find_scripts(conn, cfg, "excel openpyxl")
    assert len(res_trusted.hits) == 1
    assert res_trusted.hits[0].trust == "trusted"
    assert res_trusted.hits[0].success_rate == 1.0

    # 3 consecutive failures -> broken
    for _ in range(3):
        rep_fail = report_script_outcome(conn, cfg, saved.id, worked=False)
    assert rep_fail["trust"] == "broken"
    assert find_scripts(conn, cfg, "excel openpyxl", include_inbox=True).hits == []

    conn.close()


def test_secret_rejection_and_dedupe_and_based_on(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    conn = connect(cfg.db_path)
    init_schema(conn)

    bad = tmp_path / "bad.py"
    bad.write_text("api_key = 'sk-1234567890abcdefghijklmnop'\n", encoding="utf-8")
    rej = save_script(conn, cfg, path=bad, title="Bad", description="Has secret")
    assert rej.status == "rejected"
    assert rej.findings

    good = tmp_path / "good.py"
    good.write_text("print('clean v1')\n", encoding="utf-8")
    v1 = save_script(conn, cfg, path=good, title="Clean", description="Clean script")
    assert v1.status == "inbox"
    assert v1.id == "uncategorised/clean"

    # Exact duplicate (even with trailing whitespace difference)
    dup = tmp_path / "dup.py"
    dup.write_text("print('clean v1')   \r\n", encoding="utf-8")
    res_dup = save_script(conn, cfg, path=dup, title="Dup", description="Dup")
    assert res_dup.status == "duplicate"
    assert res_dup.id == v1.id

    # Explicit based_on creates v2
    v2_file = tmp_path / "good_v2.py"
    v2_file.write_text("print('clean v2')\n", encoding="utf-8")
    res_v2 = save_script(
        conn, cfg, path=v2_file, title="Clean", description="Clean v2", based_on=v1.id
    )
    assert res_v2.status == "new_version"
    details = get_script_details(conn, cfg, v1.id or "", include_code=True)
    assert details["version"] == 2
    assert "clean v2" in details["code"]

    conn.close()


def test_reject_binary_and_over_max_lines(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    conn = connect(cfg.db_path)
    init_schema(conn)

    bin_file = tmp_path / "bin.py"
    bin_file.write_bytes(b"\x00\x01\x02\xff")
    res_bin = save_script(conn, cfg, path=bin_file, title="Bin", description="Bin")
    assert res_bin.status == "rejected"

    huge = tmp_path / "huge.py"
    huge.write_text("\n".join(["x = 1"] * 2005), encoding="utf-8")
    assert save_script(conn, cfg, path=huge, title="Huge", description="Huge").status == "rejected"

    conn.close()


def test_fts_special_characters_and_fixtures_ingest(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    conn = connect(cfg.db_path)
    init_schema(conn)

    fixtures_dir = Path(__file__).parent / "fixtures" / "scripts"
    results = ingest_folder(conn, cfg, fixtures_dir, trust="trusted", source="fixtures")
    assert len(results) >= 30
    assert all(r.status == "inbox" for r in results)

    # Special FTS5 characters must not crash
    for weird in ['"excel"*', "a:b -c (d OR NOT)", "***", ":::", ""]:
        res = find_scripts(conn, cfg, weird)
        assert res.hits is not None

    excel_res = find_scripts(conn, cfg, "excel report header openpyxl")
    assert excel_res.hits
    assert excel_res.hits[0].id == "excel/make-report"
    conn.close()
