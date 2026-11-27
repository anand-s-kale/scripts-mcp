"""Curator Steps 4–6: Union-Find dedupe proposals, safe generalisation, smoke tests."""

from __future__ import annotations

import difflib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import BaseModel

from scripts_mcp.config import (
    MINHASH_LSH_THRESHOLD,
    MINHASH_NUM_PERM,
    SEMANTIC_DUPE_THRESHOLD,
    Config,
)
from scripts_mcp.curator.llm import CuratorLLM
from scripts_mcp.db import deserialize_f32, fetch_script_meta, has_vec_table
from scripts_mcp.dedupe import build_minhash, cosine_similarity
from scripts_mcp.ingest import save_script
from scripts_mcp.models import Language, slugify, utc_now_iso
from scripts_mcp.store import script_dir


class GeneraliseResult(BaseModel):
    """LLM response proposing CLI parameterization for hardcoded literals."""

    changed: bool
    code: str
    summary: str = ""


class UnionFind:
    """Disjoint-set data structure for clustering near-duplicate scripts."""

    def __init__(self, items: list[str]) -> None:
        self.parent: dict[str, str] = {x: x for x in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra

    def groups(self) -> list[list[str]]:
        buckets: dict[str, list[str]] = {}
        for item in self.parent:
            root = self.find(item)
            buckets.setdefault(root, []).append(item)
        return [sorted(g) for g in buckets.values() if len(g) > 1]


def find_duplicate_groups(
    conn: sqlite3.Connection,
    config: Config,
    *,
    dry_run: bool = False,
) -> list[dict[str, object]]:
    """Cluster duplicate scripts via MinHash + cosine and write merge proposals."""
    rows = conn.execute(
        """
        SELECT s.id, s.language, s.successes, s.failures, v.path
        FROM scripts s
        JOIN versions v ON v.script_id = s.id AND v.ver = s.current_ver
        WHERE s.trust IN ('trusted', 'inbox')
        ORDER BY s.id ASC
        """
    ).fetchall()
    if len(rows) < 2:
        return []

    ids = [str(r["id"]) for r in rows]
    lang_map = {str(r["id"]): str(r["language"]) for r in rows}
    rate_map = {
        str(r["id"]): (
            int(r["successes"]) / max(1, int(r["successes"]) + int(r["failures"])),
            int(r["successes"]),
        )
        for r in rows
    }

    minhashes = {}
    for r in rows:
        sid = str(r["id"])
        p = Path(str(r["path"]))
        if p.is_file():
            code = p.read_text(encoding="utf-8", errors="replace")
            minhashes[sid] = build_minhash(
                code,
                r["language"],
                num_perm=MINHASH_NUM_PERM,
            )

    vecs: dict[str, list[float]] = {}
    if has_vec_table(conn):
        vec_rows = conn.execute(
            """
            SELECT c.script_id, v.embedding
            FROM chunks c
            JOIN chunks_vec v ON v.chunk_id = c.chunk_id
            WHERE c.kind = 'summary'
            """
        ).fetchall()
        vecs = {str(vr["script_id"]): deserialize_f32(bytes(vr["embedding"])) for vr in vec_rows}

    uf = UnionFind(ids)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            if lang_map[a] != lang_map[b]:
                continue
            is_dup = False
            if a in minhashes and b in minhashes:
                if minhashes[a].jaccard(minhashes[b]) >= MINHASH_LSH_THRESHOLD:
                    is_dup = True
            if not is_dup and a in vecs and b in vecs:
                if cosine_similarity(vecs[a], vecs[b]) >= SEMANTIC_DUPE_THRESHOLD:
                    is_dup = True
            if is_dup:
                uf.union(a, b)

    proposals: list[dict[str, object]] = []
    for group in uf.groups():
        ranked = sorted(group, key=lambda sid: rate_map[sid], reverse=True)
        keep_id = ranked[0]
        remove_ids = ranked[1:]
        prop_id = f"merge-{slugify(keep_id)}"
        prop: dict[str, object] = {
            "id": prop_id,
            "kind": "merge",
            "keep_id": keep_id,
            "remove_ids": remove_ids,
            "created_at": utc_now_iso(),
        }
        proposals.append(prop)
        if not dry_run:
            prop_dir = config.proposals_dir / prop_id
            prop_dir.mkdir(parents=True, exist_ok=True)
            (prop_dir / "proposal.json").write_text(
                json.dumps(prop, indent=2), encoding="utf-8"
            )
    return proposals


def _validate_candidate_in_sandbox(
    code: str,
    language: Language,
    existing_test: Path | None,
) -> tuple[bool, str]:
    """Validate candidate script in an isolated temp dir with a 10 s timeout."""
    if language != "python":
        return False, "Auto-validation only supported for Python scripts."

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        candidate = tmp_dir / "script.py"
        candidate.write_text(code, encoding="utf-8")

        checks: list[list[str]] = [
            [sys.executable, "-m", "py_compile", str(candidate)],
            [sys.executable, "-m", "ruff", "check", str(candidate)],
            [sys.executable, str(candidate), "--help"],
        ]
        if existing_test is not None and existing_test.is_file():
            test_copy = tmp_dir / "test_script.py"
            shutil.copy2(existing_test, test_copy)
            checks.append([sys.executable, "-m", "pytest", str(test_copy)])

        for cmd in checks:
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(tmp_dir),
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except subprocess.TimeoutExpired:
                return False, f"Timeout running {' '.join(cmd)}"
            if proc.returncode != 0:
                return False, f"Failed ({proc.returncode}): {' '.join(cmd)}"

    return True, "All checks passed."


def generalise_scripts(
    conn: sqlite3.Connection,
    config: Config,
    llm: CuratorLLM | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, list[str]]:
    """Propose (and safely auto-accept) CLI parameterization for trusted scripts."""
    summary: dict[str, list[str]] = {"auto_accepted": [], "proposed": []}
    if llm is None:
        return summary

    rows = conn.execute(
        "SELECT id FROM scripts WHERE trust = 'trusted' ORDER BY id ASC"
    ).fetchall()
    for row in rows:
        meta = fetch_script_meta(conn, str(row["id"]))
        if meta is None:
            continue
        ver_obj = next((v for v in meta.versions if v.ver == meta.current_ver), None)
        if ver_obj is None or not Path(ver_obj.path).is_file():
            continue

        orig_code = Path(ver_obj.path).read_text(encoding="utf-8", errors="replace")
        prompt = (
            "If this script has hardcoded literals (file paths, URLs, sheet names), "
            "refactor them into CLI arguments (e.g. argparse) keeping the old values as defaults. "
            "Return JSON: {\"changed\": bool, \"code\": \"full updated script\", "
            "\"summary\": \"one-line summary\"}.\n\n"
            f"```text\n{orig_code[:6000]}\n```"
        )
        res = llm.complete_json(prompt, GeneraliseResult)
        if res is None or not res.changed or not res.code.strip():
            continue

        diff_text = "".join(
            difflib.unified_diff(
                orig_code.splitlines(keepends=True),
                res.code.splitlines(keepends=True),
                fromfile=f"{meta.id}@v{meta.current_ver}",
                tofile=f"{meta.id}@v{meta.current_ver + 1}",
            )
        )
        if not diff_text:
            continue

        sdir = script_dir(config, meta.collection, meta.slug)
        test_file = sdir / "tests" / "test_script.py"
        passed, reason = _validate_candidate_in_sandbox(
            res.code, meta.language, test_file if test_file.is_file() else None
        )

        if passed:
            summary["auto_accepted"].append(meta.id)
            if not dry_run:
                with tempfile.NamedTemporaryFile(
                    "w", suffix=".py", encoding="utf-8", delete=False
                ) as tmp:
                    tmp.write(res.code)
                    tmp_path = Path(tmp.name)
                try:
                    save_script(
                        conn,
                        config,
                        path=tmp_path,
                        title=meta.title,
                        description=meta.description,
                        based_on=meta.id,
                        source="curator",
                    )
                finally:
                    tmp_path.unlink(missing_ok=True)
        else:
            summary["proposed"].append(meta.id)
            if not dry_run:
                prop_id = f"gen-{slugify(meta.id)}"
                prop_dir = config.proposals_dir / prop_id
                prop_dir.mkdir(parents=True, exist_ok=True)
                cand_path = prop_dir / f"candidate{Path(ver_obj.path).suffix}"
                cand_path.write_text(res.code, encoding="utf-8")
                (prop_dir / "patch.diff").write_text(diff_text, encoding="utf-8")
                (prop_dir / "proposal.json").write_text(
                    json.dumps(
                        {
                            "id": prop_id,
                            "kind": "generalise",
                            "script_id": meta.id,
                            "summary": res.summary,
                            "validation_note": reason,
                            "candidate_path": str(cand_path),
                            "created_at": utc_now_iso(),
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
    return summary


def write_smoke_tests(
    conn: sqlite3.Connection,
    config: Config,
    *,
    dry_run: bool = False,
) -> list[str]:
    """Generate minimal smoke tests (py_compile + --help) for trusted Python scripts."""
    created: list[str] = []
    rows = conn.execute(
        "SELECT id FROM scripts WHERE trust = 'trusted' AND language = 'python'"
    ).fetchall()
    for row in rows:
        meta = fetch_script_meta(conn, str(row["id"]))
        if meta is None:
            continue
        sdir = script_dir(config, meta.collection, meta.slug)
        test_path = sdir / "tests" / "test_script.py"
        if test_path.is_file():
            continue
        created.append(meta.id)
        if not dry_run:
            test_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.write_text(
                '"""Auto-generated smoke test for script."""\n\n'
                "import subprocess\n"
                "import sys\n"
                "from pathlib import Path\n\n\n"
                "def test_script_help_and_compile() -> None:\n"
                "    script = Path(__file__).resolve().parent / 'script.py'\n"
                "    if not script.is_file():\n"
                "        return\n"
                "    subprocess.run(\n"
                "        [sys.executable, '-m', 'py_compile', str(script)], check=True\n"
                "    )\n"
                "    subprocess.run(\n"
                "        [sys.executable, str(script), '--help'], check=True, timeout=10\n"
                "    )\n",
                encoding="utf-8",
            )
    return created
