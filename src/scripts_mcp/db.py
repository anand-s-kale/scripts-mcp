"""SQLite database connection, schema, FTS5 + sqlite-vec sync, and query helpers."""

from __future__ import annotations

import json
import re
import sqlite3
import struct
from pathlib import Path
from typing import Any

try:
    import sqlite_vec
except ImportError:
    sqlite_vec = None  # type: ignore[assignment]

from scripts_mcp.models import (
    ChunkRecord,
    DepSpec,
    ParamSpec,
    PendingUpdate,
    ScriptMeta,
    ScriptVersion,
    utc_now_iso,
)

SCHEMA_VERSION = "2"

_FTS_OPERATORS = frozenset({"AND", "OR", "NOT", "NEAR"})
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "back",
        "be",
        "by",
        "do",
        "file",
        "files",
        "for",
        "from",
        "get",
        "has",
        "have",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "local",
        "make",
        "multiple",
        "my",
        "new",
        "no",
        "not",
        "of",
        "on",
        "or",
        "out",
        "over",
        "run",
        "script",
        "scripts",
        "set",
        "several",
        "single",
        "that",
        "the",
        "this",
        "to",
        "under",
        "up",
        "use",
        "using",
        "via",
        "what",
        "with",
    }
)


def content_tokens(query: str) -> list[str]:
    """Extract unique lowercase content tokens (excluding stopwords and 1-char tokens)."""
    tokens = _TOKEN_RE.findall(query.lower())
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if len(tok) < 2 or tok in _STOPWORDS or tok.upper() in _FTS_OPERATORS:
            continue
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


class ModelMismatchError(RuntimeError):
    """Raised when index.db was built with a different embedding model or dimension."""


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS scripts (
  id                   TEXT PRIMARY KEY,
  collection           TEXT NOT NULL,
  slug                 TEXT NOT NULL,
  title                TEXT NOT NULL,
  description          TEXT NOT NULL,
  language             TEXT NOT NULL,
  usage                TEXT,
  params_json          TEXT,
  deps_json            TEXT,
  tags_json            TEXT,
  trust                TEXT NOT NULL DEFAULT 'inbox',
  current_ver          INTEGER NOT NULL DEFAULT 1,
  source               TEXT,
  created_at           TEXT NOT NULL,
  updated_at           TEXT NOT NULL,
  uses                 INTEGER NOT NULL DEFAULT 0,
  successes            INTEGER NOT NULL DEFAULT 0,
  failures                INTEGER NOT NULL DEFAULT 0,
  consecutive_failures    INTEGER NOT NULL DEFAULT 0,
  last_success            TEXT,
  synthetic_queries_json  TEXT,
  entities_json           TEXT,
  generalise_reviewed_ver INTEGER NOT NULL DEFAULT 0,
  pending_json            TEXT
);

CREATE TABLE IF NOT EXISTS versions (
  script_id   TEXT NOT NULL REFERENCES scripts(id) ON DELETE CASCADE,
  ver         INTEGER NOT NULL,
  path        TEXT NOT NULL,
  sha256      TEXT NOT NULL,
  lines       INTEGER NOT NULL,
  created_at  TEXT NOT NULL,
  note        TEXT,
  PRIMARY KEY (script_id, ver)
);

CREATE TABLE IF NOT EXISTS chunks (
  chunk_id    INTEGER PRIMARY KEY,
  script_id   TEXT NOT NULL REFERENCES scripts(id) ON DELETE CASCADE,
  ver         INTEGER NOT NULL,
  kind        TEXT NOT NULL,
  name        TEXT,
  start_line  INTEGER,
  end_line    INTEGER,
  text        TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text,
  name,
  content='chunks',
  content_rowid='chunk_id'
);

CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, text, name) VALUES (new.chunk_id, new.text, new.name);
END;

CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, text, name)
  VALUES ('delete', old.chunk_id, old.text, old.name);
END;

CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, text, name)
  VALUES ('delete', old.chunk_id, old.text, old.name);
  INSERT INTO chunks_fts(rowid, text, name) VALUES (new.chunk_id, new.text, new.name);
END;

CREATE TABLE IF NOT EXISTS aliases (
  old_id TEXT PRIMARY KEY,
  new_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id           INTEGER PRIMARY KEY,
  ts           TEXT NOT NULL,
  agent        TEXT,
  session_id   TEXT,
  kind         TEXT NOT NULL,
  query        TEXT,
  script_id    TEXT,
  payload_json TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);
"""


def serialize_f32(vec: list[float]) -> bytes:
    """Serialize a float vector into little-endian float32 bytes for sqlite-vec."""
    return struct.pack(f"{len(vec)}f", *vec)


def deserialize_f32(blob: bytes) -> list[float]:
    """Deserialize little-endian float32 bytes from sqlite-vec."""
    count = len(blob) // 4
    return list(struct.unpack(f"{count}f", blob))


def has_sqlite_vec() -> bool:
    """Return True when the optional sqlite-vec extension package is installed."""
    return sqlite_vec is not None


def has_vec_table(conn: sqlite3.Connection) -> bool:
    """Return True when chunks_vec exists AND is usable on this connection."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunks_vec'"
    ).fetchone()
    if row is None:
        return False
    try:
        conn.execute("SELECT 1 FROM chunks_vec LIMIT 0")
        return True
    except sqlite3.OperationalError:
        return False


def connect(db_path: Path, *, load_vec: bool = True) -> sqlite3.Connection:
    """Open a SQLite connection with WAL mode, foreign keys, and optional sqlite-vec."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    if load_vec and sqlite_vec is not None:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    return conn


def _migrate_scripts_columns(conn: sqlite3.Connection) -> None:
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(scripts)").fetchall()}
    if "synthetic_queries_json" not in cols:
        conn.execute("ALTER TABLE scripts ADD COLUMN synthetic_queries_json TEXT")
    if "entities_json" not in cols:
        conn.execute("ALTER TABLE scripts ADD COLUMN entities_json TEXT")
    if "generalise_reviewed_ver" not in cols:
        conn.execute(
            "ALTER TABLE scripts ADD COLUMN generalise_reviewed_ver INTEGER NOT NULL DEFAULT 0"
        )
    if "pending_json" not in cols:
        conn.execute("ALTER TABLE scripts ADD COLUMN pending_json TEXT")


def init_schema(
    conn: sqlite3.Connection,
    *,
    embed_model: str | None = None,
    embed_dims: int = 384,
    check_model: bool = False,
) -> None:
    """Create tables, FTS5 triggers, optional chunks_vec virtual table, and check model meta."""
    conn.executescript(SCHEMA_SQL)
    _migrate_scripts_columns(conn)
    if sqlite_vec is not None:
        try:
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec "
                f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{embed_dims}])"
            )
        except sqlite3.OperationalError:
            # Connection opened with load_vec=False
            pass
    set_meta(conn, "schema_version", SCHEMA_VERSION)

    if embed_model is not None:
        stored_model = get_meta(conn, "embed_model")
        stored_dims = get_meta(conn, "dims")
        if stored_model is None:
            set_meta(conn, "embed_model", embed_model)
            set_meta(conn, "dims", str(embed_dims))
        elif check_model and (stored_model != embed_model or stored_dims != str(embed_dims)):
            raise ModelMismatchError(
                f"Index built with '{stored_model}' ({stored_dims}d), "
                f"but config specifies '{embed_model}' ({embed_dims}d). "
                "Run 'scripts-mcp reindex'."
            )
    conn.commit()


def recreate_vec_table(conn: sqlite3.Connection, embed_model: str, embed_dims: int) -> None:
    """Drop and recreate chunks_vec only when sqlite-vec is loaded on this connection."""
    if sqlite_vec is None:
        return
    try:
        conn.execute("SELECT vec_version()")
    except sqlite3.OperationalError:
        return
    conn.execute("DROP TABLE IF EXISTS chunks_vec")
    conn.execute(
        f"CREATE VIRTUAL TABLE chunks_vec "
        f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{embed_dims}])"
    )
    set_meta(conn, "embed_model", embed_model)
    set_meta(conn, "dims", str(embed_dims))
    conn.commit()


def escape_fts_query(query: str) -> str:
    """Sanitize a user query for safe FTS5 MATCH execution."""
    tokens = _TOKEN_RE.findall(query)
    safe: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if tok.upper() in _FTS_OPERATORS:
            continue
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            safe.append(f'"{tok}"')
    return " OR ".join(safe)


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    """Retrieve a metadata value by key."""
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row is not None and row["value"] is not None else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Set a metadata key/value pair."""
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def resolve_alias(conn: sqlite3.Connection, script_id: str) -> str:
    """Follow alias chain (with cycle guard) to the canonical script_id."""
    seen: set[str] = set()
    current = script_id
    while current not in seen:
        seen.add(current)
        row = conn.execute(
            "SELECT new_id FROM aliases WHERE old_id = ?", (current,)
        ).fetchone()
        if row is None:
            return current
        current = str(row["new_id"])
    return current


def upsert_script(conn: sqlite3.Connection, meta: ScriptMeta) -> None:
    """Insert or update a row in the scripts table."""
    conn.execute(
        """
        INSERT INTO scripts (
          id, collection, slug, title, description, language, usage,
          params_json, deps_json, tags_json, trust, current_ver, source,
          created_at, updated_at, uses, successes, failures, consecutive_failures, last_success,
          synthetic_queries_json, entities_json, generalise_reviewed_ver, pending_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          collection = excluded.collection,
          slug = excluded.slug,
          title = excluded.title,
          description = excluded.description,
          language = excluded.language,
          usage = excluded.usage,
          params_json = excluded.params_json,
          deps_json = excluded.deps_json,
          tags_json = excluded.tags_json,
          trust = excluded.trust,
          current_ver = excluded.current_ver,
          source = excluded.source,
          updated_at = excluded.updated_at,
          uses = excluded.uses,
          successes = excluded.successes,
          failures = excluded.failures,
          consecutive_failures = excluded.consecutive_failures,
          last_success = excluded.last_success,
          synthetic_queries_json = excluded.synthetic_queries_json,
          entities_json = excluded.entities_json,
          generalise_reviewed_ver = excluded.generalise_reviewed_ver,
          pending_json = excluded.pending_json
        """,
        (
            meta.id,
            meta.collection,
            meta.slug,
            meta.title,
            meta.description[:300],
            meta.language,
            meta.usage,
            json.dumps([p.model_dump() for p in meta.params]),
            json.dumps([d.model_dump() for d in meta.deps]),
            json.dumps(meta.tags),
            meta.trust,
            meta.current_ver,
            meta.source,
            meta.created_at,
            meta.updated_at,
            meta.uses,
            meta.successes,
            meta.failures,
            meta.consecutive_failures,
            meta.last_success,
            json.dumps(meta.synthetic_queries),
            json.dumps(meta.entities),
            meta.generalise_reviewed_ver,
            meta.pending.model_dump_json() if meta.pending is not None else None,
        ),
    )


def insert_version(conn: sqlite3.Connection, ver: ScriptVersion) -> None:
    """Insert or replace a version row."""
    conn.execute(
        """
        INSERT OR REPLACE INTO versions (script_id, ver, path, sha256, lines, created_at, note)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (ver.script_id, ver.ver, ver.path, ver.sha256, ver.lines, ver.created_at, ver.note),
    )


def replace_chunks(
    conn: sqlite3.Connection,
    script_id: str,
    chunks: list[ChunkRecord],
    vectors: list[list[float]] | None = None,
) -> list[int]:
    """Delete existing chunks (+ optional vectors) for script_id and insert new ones."""
    vec_enabled = has_vec_table(conn)
    if vec_enabled:
        old_rows = conn.execute(
            "SELECT chunk_id FROM chunks WHERE script_id = ?", (script_id,)
        ).fetchall()
        for row in old_rows:
            conn.execute("DELETE FROM chunks_vec WHERE chunk_id = ?", (int(row["chunk_id"]),))

    conn.execute("DELETE FROM chunks WHERE script_id = ?", (script_id,))
    ids: list[int] = []
    for idx, ch in enumerate(chunks):
        cur = conn.execute(
            """
            INSERT INTO chunks (script_id, ver, kind, name, start_line, end_line, text)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (ch.script_id, ch.ver, ch.kind, ch.name, ch.start_line, ch.end_line, ch.text),
        )
        if cur.lastrowid is not None:
            cid = int(cur.lastrowid)
            ids.append(cid)
            if vec_enabled and vectors is not None and idx < len(vectors):
                conn.execute(
                    "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?, ?)",
                    (cid, serialize_f32(vectors[idx])),
                )
    return ids


def row_to_script_meta(
    row: sqlite3.Row, versions: list[ScriptVersion] | None = None
) -> ScriptMeta:
    """Convert a SQLite Row from scripts into ScriptMeta."""
    params_raw = json.loads(row["params_json"]) if row["params_json"] else []
    deps_raw = json.loads(row["deps_json"]) if row["deps_json"] else []
    tags_raw = json.loads(row["tags_json"]) if row["tags_json"] else []
    row_keys = row.keys()
    syn_raw = (
        json.loads(row["synthetic_queries_json"])
        if "synthetic_queries_json" in row_keys and row["synthetic_queries_json"]
        else []
    )
    ent_raw = (
        json.loads(row["entities_json"])
        if "entities_json" in row_keys and row["entities_json"]
        else []
    )
    rev_ver = (
        int(row["generalise_reviewed_ver"] or 0)
        if "generalise_reviewed_ver" in row_keys
        else 0
    )
    return ScriptMeta(
        id=str(row["id"]),
        collection=str(row["collection"]),
        slug=str(row["slug"]),
        title=str(row["title"]),
        description=str(row["description"]),
        language=row["language"],
        usage=row["usage"],
        params=[ParamSpec.model_validate(p) for p in params_raw],
        deps=[DepSpec.model_validate(d) for d in deps_raw],
        tags=[str(t) for t in tags_raw],
        trust=row["trust"],
        current_ver=int(row["current_ver"]),
        source=row["source"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        uses=int(row["uses"]),
        successes=int(row["successes"]),
        failures=int(row["failures"]),
        consecutive_failures=int(row["consecutive_failures"]),
        last_success=row["last_success"],
        synthetic_queries=[str(q) for q in syn_raw],
        entities=[str(e) for e in ent_raw],
        generalise_reviewed_ver=rev_ver,
        pending=(
            PendingUpdate.model_validate_json(row["pending_json"])
            if "pending_json" in row_keys and row["pending_json"]
            else None
        ),
        versions=versions or [],
    )


def fetch_script_meta(conn: sqlite3.Connection, script_id: str) -> ScriptMeta | None:
    """Fetch ScriptMeta (including versions) by id or alias."""
    canonical = resolve_alias(conn, script_id)
    row = conn.execute("SELECT * FROM scripts WHERE id = ?", (canonical,)).fetchone()
    if row is None:
        return None
    ver_rows = conn.execute(
        "SELECT * FROM versions WHERE script_id = ? ORDER BY ver ASC",
        (canonical,),
    ).fetchall()
    versions = [
        ScriptVersion(
            script_id=str(vr["script_id"]),
            ver=int(vr["ver"]),
            path=str(vr["path"]),
            sha256=str(vr["sha256"]),
            lines=int(vr["lines"]),
            created_at=str(vr["created_at"]),
            note=vr["note"],
        )
        for vr in ver_rows
    ]
    return row_to_script_meta(row, versions=versions)


def log_event(
    conn: sqlite3.Connection,
    kind: str,
    *,
    agent: str | None = None,
    session_id: str | None = None,
    query: str | None = None,
    script_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Record an MCP tool call in the events table."""
    conn.execute(
        """
        INSERT INTO events (ts, agent, session_id, kind, query, script_id, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            utc_now_iso(),
            agent,
            session_id,
            kind,
            query,
            script_id,
            json.dumps(payload, separators=(",", ":")) if payload is not None else None,
        ),
    )
