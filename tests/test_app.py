"""Tests for Phase 5 FastAPI desktop app backend (auth + all 6 screens)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.backend import create_app  # noqa: E402
from scripts_mcp.config import Config  # noqa: E402
from scripts_mcp.db import connect, init_schema  # noqa: E402
from scripts_mcp.ingest import save_script  # noqa: E402


def test_desktop_app_auth_and_all_six_screens(tmp_path: Path) -> None:
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    cfg.ensure_dirs()
    conn = connect(cfg.db_path)
    init_schema(conn, embed_model=cfg.embed_model, embed_dims=cfg.embed_dims)

    s_path = tmp_path / "demo.py"
    s_path.write_text("print('v1')\n", encoding="utf-8")
    save_script(
        conn, cfg, path=s_path, title="Demo Script", description="Demo desc",
        collection="misc", trust="trusted",
    )
    s_v2 = tmp_path / "demo2.py"
    s_v2.write_text("print('v2')\n", encoding="utf-8")
    save_script(
        conn, cfg, path=s_v2, title="Demo Script", description="Demo desc",
        based_on="misc/demo-script",
    )
    conn.close()

    # Seed an inbox item and a proposal
    inbox_item = cfg.inbox_dir / "abc123def456"
    inbox_item.mkdir(parents=True)
    (inbox_item / "script.py").write_text("print('from inbox')\n", encoding="utf-8")

    prop_dir = cfg.proposals_dir / "new-col-devops"
    prop_dir.mkdir(parents=True)
    (prop_dir / "proposal.json").write_text(
        json.dumps(
            {"id": "new-col-devops", "kind": "new_collection", "collection_name": "devops"}
        ),
        encoding="utf-8",
    )

    token = "secret-test-token"
    client = TestClient(create_app(cfg, token=token), base_url="http://127.0.0.1")
    headers = {"X-Scripts-Token": token}

    # 1. Auth enforcement; the token is never embedded in served HTML (P2)
    assert client.get("/api/collections").status_code == 401
    assert client.get("/api/collections", headers={"X-Scripts-Token": "wrong"}).status_code == 401
    index = client.get("/")
    assert index.status_code == 200
    assert token not in index.text

    # 2. Library + Search
    cols = client.get("/api/collections", headers=headers).json()
    assert cols == [{"collection": "misc", "count": 1}]
    scripts = client.get("/api/scripts", headers=headers).json()
    assert len(scripts) == 1

    # 3. Pending v2 of a trusted script (P3): shown with a diff, served only once approved
    detail = client.get("/api/scripts/misc/demo-script", headers=headers).json()
    assert detail["meta"]["pending"]["ver"] == 2
    assert "v1" in detail["code"]
    assert "+print('v2')" in detail["pending_diff"]
    appr = client.post("/api/scripts/misc/demo-script/pending/approve", headers=headers)
    assert appr.status_code == 200 and appr.json()["current_ver"] == 2
    again = client.post("/api/scripts/misc/demo-script/pending/approve", headers=headers)
    assert again.status_code == 409

    # Detail + Diff + Status update
    detail = client.get(
        "/api/scripts/misc/demo-script?diff_from=1&diff_to=2", headers=headers
    ).json()
    assert "v2" in detail["code"]
    assert "-print('v1')" in detail["diff"]
    assert "+print('v2')" in detail["diff"]

    st_res = client.post(
        "/api/scripts/misc/demo-script/status", json={"trust": "deprecated"}, headers=headers
    )
    assert st_res.status_code == 200 and st_res.json()["trust"] == "deprecated"

    # 4. Inbox approve
    inbox = client.get("/api/inbox", headers=headers).json()
    assert len(inbox) == 1
    app_res = client.post(
        "/api/inbox/abc123def456/approve",
        json={"title": "Inbox Approved", "description": "Approved", "collection": "misc"},
        headers=headers,
    )
    assert app_res.status_code == 200

    # 5. Proposals accept
    props = client.get("/api/proposals", headers=headers).json()
    assert len(props) == 1
    acc = client.post("/api/proposals/new-col-devops/accept", headers=headers)
    assert acc.status_code == 200

    # 6. Stats & Settings/Taxonomy
    stats = client.get("/api/stats", headers=headers).json()
    assert stats["total_scripts"] == 2
    tax = client.get("/api/taxonomy", headers=headers).json()
    assert "devops" in tax["collections"]
    put_tax = client.put(
        "/api/taxonomy", json={"collections": [*tax["collections"], "custom"]}, headers=headers
    )
    assert "custom" in put_tax.json()["collections"]

    # P1: path traversal on inbox/proposal endpoints must never delete data_dir
    for bad_url in (
        "/api/inbox/%2E%2E/reject",
        "/api/inbox/..%5Cfoo/approve",
        "/api/proposals/%2E%2E/reject",
        "/api/proposals/..%5Cfoo/accept",
    ):
        resp = client.post(
            bad_url,
            json={"title": "x", "description": "x"} if "approve" in bad_url else None,
            headers=headers,
        )
        assert resp.status_code in (400, 404)
    assert cfg.db_path.is_file()
    assert cfg.library_dir.is_dir()


@pytest.mark.parametrize("host", ["evil.example", "attacker.test:8080", "127.0.0.1.nip.io"])
def test_desktop_app_rejects_foreign_host_header(tmp_path: Path, host: str) -> None:
    """P2: a DNS-rebound page reaches 127.0.0.1 with a foreign Host header; refuse it."""
    cfg = Config(data_dir=tmp_path / ".scripts-mcp")
    token = "t0k3n"
    client = TestClient(create_app(cfg, token=token), base_url="http://127.0.0.1")
    for path in ("/", "/api/collections"):
        resp = client.get(path, headers={"Host": host, "X-Scripts-Token": token})
        assert resp.status_code == 400, (host, path)
    ok = client.get(
        "/api/collections", headers={"Host": "localhost:5173", "X-Scripts-Token": token}
    )
    assert ok.status_code == 200
