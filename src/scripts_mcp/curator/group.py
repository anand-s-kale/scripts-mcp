"""Curator Step 3: taxonomy management and grouping uncategorised scripts."""

from __future__ import annotations

import json
import sqlite3

import yaml
from pydantic import BaseModel

from scripts_mcp.config import DEFAULT_TAXONOMY, Config
from scripts_mcp.curator.llm import CuratorLLM
from scripts_mcp.db import fetch_script_meta, upsert_script
from scripts_mcp.models import slugify, utc_now_iso
from scripts_mcp.store import safe_child, write_meta_mirror


class GroupDecision(BaseModel):
    """LLM classification decision for an uncategorised script."""

    collection: str
    new_collection_proposal: str | None = None


def ensure_taxonomy(config: Config) -> list[str]:
    """Load taxonomy.yaml or create it with DEFAULT_TAXONOMY."""
    config.ensure_dirs()
    if not config.taxonomy_path.is_file():
        config.taxonomy_path.write_text(
            yaml.safe_dump({"collections": DEFAULT_TAXONOMY}, sort_keys=False),
            encoding="utf-8",
        )
        return list(DEFAULT_TAXONOMY)
    raw = yaml.safe_load(config.taxonomy_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("collections"), list):
        return [str(c) for c in raw["collections"]]
    if isinstance(raw, list):
        return [str(c) for c in raw]
    return list(DEFAULT_TAXONOMY)


def save_taxonomy(config: Config, collections: list[str]) -> list[str]:
    """Persist an updated taxonomy list to taxonomy.yaml."""
    cleaned = [c.strip().lower() for c in collections if c.strip()]
    config.ensure_dirs()
    config.taxonomy_path.write_text(
        yaml.safe_dump({"collections": cleaned}, sort_keys=False),
        encoding="utf-8",
    )
    return cleaned


def group_uncategorised(
    conn: sqlite3.Connection,
    config: Config,
    llm: CuratorLLM | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, list[str]]:
    """Classify uncategorised scripts into the fixed taxonomy or propose new collections."""
    taxonomy = ensure_taxonomy(config)
    result: dict[str, list[str]] = {"grouped": [], "proposed_collections": []}
    if llm is None:
        return result

    rows = conn.execute(
        "SELECT id, title, description, tags_json FROM scripts WHERE collection = 'uncategorised'"
    ).fetchall()

    for row in rows:
        sid = str(row["id"])
        prompt = (
            f"Choose the best collection from {taxonomy} for this script.\n"
            f"Title: {row['title']}\nDescription: {row['description']}\n"
            "Return JSON: {\"collection\": \"<chosen or uncategorised>\", "
            "\"new_collection_proposal\": null_or_name}"
        )
        decision = llm.complete_json(prompt, GroupDecision)
        if decision is None:
            continue

        if decision.new_collection_proposal and decision.new_collection_proposal not in taxonomy:
            raw_prop = decision.new_collection_proposal.strip()
            col_slug = slugify(raw_prop)
            if (
                raw_prop
                and col_slug
                and "/" not in raw_prop
                and "\\" not in raw_prop
                and ".." not in raw_prop
                and ":" not in raw_prop
            ):
                result["proposed_collections"].append(col_slug)
                if not dry_run:
                    prop_dir = safe_child(config.proposals_dir, f"new-col-{col_slug}")
                    prop_dir.mkdir(parents=True, exist_ok=True)
                    (prop_dir / "proposal.json").write_text(
                        json.dumps(
                            {
                                "id": prop_dir.name,
                                "kind": "new_collection",
                                "script_id": sid,
                                "collection_name": col_slug,
                                "created_at": utc_now_iso(),
                            },
                            indent=2,
                        ),
                        encoding="utf-8",
                    )

        if decision.collection in taxonomy and decision.collection != "uncategorised":
            result["grouped"].append(f"{sid} -> {decision.collection}")
            if not dry_run:
                meta = fetch_script_meta(conn, sid)
                if meta is not None:
                    meta.collection = decision.collection
                    meta.updated_at = utc_now_iso()
                    upsert_script(conn, meta)
                    write_meta_mirror(config, meta)
    if not dry_run:
        conn.commit()
    return result
