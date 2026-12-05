"""Pydantic v2 data models and identifier/language helpers."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

Language = Literal["python", "powershell", "javascript", "typescript", "bash", "batch"]
TrustState = Literal["inbox", "trusted", "deprecated", "broken"]
ChunkKind = Literal["summary", "function", "class", "module", "window", "synthetic_query"]

EXT_TO_LANG: dict[str, Language] = {
    ".py": "python",
    ".ps1": "powershell",
    ".psm1": "powershell",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".sh": "bash",
    ".bat": "batch",
    ".cmd": "batch",
}

LANG_TO_EXT: dict[str, str] = {
    "python": ".py",
    "powershell": ".ps1",
    "javascript": ".js",
    "typescript": ".ts",
    "bash": ".sh",
    "batch": ".bat",
}

SCRIPT_EXTENSIONS: frozenset[str] = frozenset(EXT_TO_LANG.keys())


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def slugify(text: str, max_len: int = 60) -> str:
    """Convert text into a lowercase URL/path-safe slug (a-z0-9-, max 60 chars)."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if not cleaned:
        return "script"
    return cleaned[:max_len].strip("-") or "script"


def detect_language(path: Path) -> Language:
    """Detect script language from file extension."""
    ext = path.suffix.lower()
    lang = EXT_TO_LANG.get(ext)
    if lang is None:
        raise ValueError(f"Unsupported script extension: {ext or '(none)'}")
    return lang


def language_extension(language: str) -> str:
    """Return the canonical file extension for a script language."""
    ext = LANG_TO_EXT.get(language)
    if ext is None:
        raise ValueError(f"Unsupported language: {language}")
    return ext


class ParamSpec(BaseModel):
    """CLI parameter metadata for a script."""

    name: str
    type: str = "str"
    default: str | None = None
    help: str = ""


class DepSpec(BaseModel):
    """External package/module dependency for a script."""

    name: str
    version: str | None = None


class ScriptVersion(BaseModel):
    """A single immutable version of a script on disk."""

    script_id: str
    ver: int
    path: str
    sha256: str
    lines: int
    created_at: str
    note: str | None = None


class PendingUpdate(BaseModel):
    """A new version of a trusted script waiting for owner approval (P3).

    The file is already stored as version ``ver``, but ``current_ver`` (the version that
    search, get and copy serve) is not moved until the owner promotes it.
    """

    ver: int
    title: str
    description: str = Field(max_length=300)
    usage: str | None = None
    params: list[ParamSpec] = Field(default_factory=list)
    deps: list[DepSpec] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    synthetic_queries: list[str] | None = None
    entities: list[str] | None = None
    source: str | None = None
    created_at: str


class ScriptMeta(BaseModel):
    """Full metadata for a script in the library (mirrored to meta.json)."""

    id: str
    collection: str
    slug: str
    title: str
    description: str = Field(max_length=300)
    language: Language
    usage: str | None = None
    params: list[ParamSpec] = Field(default_factory=list)
    deps: list[DepSpec] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    trust: TrustState = "inbox"
    current_ver: int = 1
    source: str | None = None
    created_at: str
    updated_at: str
    uses: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    last_success: str | None = None
    near_duplicate_of: str | None = None
    synthetic_queries: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    generalise_reviewed_ver: int = 0
    pending: PendingUpdate | None = None
    versions: list[ScriptVersion] = Field(default_factory=list)


class ChunkRecord(BaseModel):
    """A searchable chunk belonging to a script version."""

    chunk_id: int | None = None
    script_id: str
    ver: int
    kind: ChunkKind
    name: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    text: str


class SearchHit(BaseModel):
    """Compact search result returned by find_script (no full code)."""

    id: str
    title: str
    language: str
    description: str
    usage: str | None = None
    params: list[str] = Field(default_factory=list)
    deps: list[str] = Field(default_factory=list)
    trust: TrustState
    success_rate: float
    score: float
    lines: int


class CatalogEntry(BaseModel):
    """Ultra-compact script entry for agent-side semantic matching when BM25 misses."""

    id: str
    language: str
    title: str
    tags: list[str] = Field(default_factory=list)


class CopyResponse(BaseModel):
    """MCP response payload for copy_script."""

    path: str
    usage: str | None = None
    deps: list[str] = Field(default_factory=list)
    next: str = "Edit only what differs, then run it."


class FindResponse(BaseModel):
    """MCP response payload for find_script."""

    hits: list[SearchHit]
    hint: str
    catalog: list[CatalogEntry] = Field(default_factory=list)
    mode: str = "agent"
    copied_id: str | None = None
    copied: CopyResponse | None = None
    copy_error: str | None = None


class SecretFinding(BaseModel):
    """A secret match location (never includes the matched secret value)."""

    line: int
    kind: str


class SaveResponse(BaseModel):
    """MCP response payload for save_script."""

    id: str | None = None
    status: Literal["inbox", "new_version", "pending_version", "duplicate", "rejected"]
    reason: str
    findings: list[SecretFinding] = Field(default_factory=list)


class CollectionCount(BaseModel):
    """Collection summary returned by list_collections."""

    collection: str
    count: int


class EventRecord(BaseModel):
    """Logged MCP tool event."""

    id: int | None = None
    ts: str
    agent: str | None = None
    session_id: str | None = None
    kind: Literal["find", "get", "copy", "save", "report"]
    query: str | None = None
    script_id: str | None = None
    payload_json: str | None = None
