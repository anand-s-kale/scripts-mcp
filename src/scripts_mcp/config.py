"""Configuration and constants for ScriptsMCP."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SearchMode = Literal["agent", "bm25", "vector", "hybrid", "hybrid+rerank"]
CuratorBackend = Literal["auto", "claude", "agy", "codex", "gemini", "ollama", "none"]

TRUST_MULTIPLIER: dict[str, float] = {
    "trusted": 1.0,
    "inbox": 0.7,
}

MINHASH_NUM_PERM = 128
MINHASH_LSH_THRESHOLD = 0.8
SEMANTIC_DUPE_THRESHOLD = 0.92
RRF_K = 60
RERANK_CANDIDATES = 6
RERANK_SIGMOID_SHIFT = 0.0
RERANK_SIGMOID_TEMP = 1.0
SUCCESS_BOOST = 0.05
RECENCY_BOOST = 0.02

DEFAULT_TAXONOMY: list[str] = [
    "excel",
    "word",
    "pdf",
    "csv-data",
    "files-folders",
    "http-api",
    "web-scraping",
    "git",
    "windows-system",
    "powershell-admin",
    "images",
    "text-processing",
    "database",
    "testing",
    "android-adb",
    "ai-llm",
    "misc",
]


def _default_data_dir() -> Path:
    env_home = os.environ.get("SCRIPTS_MCP_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".scripts-mcp").resolve()


@dataclass
class Config:
    """Runtime configuration with environment variable overrides."""

    data_dir: Path = field(default_factory=_default_data_dir)
    agent: str = field(default_factory=lambda: os.environ.get("SCRIPTS_MCP_AGENT", "unknown"))
    embed_model: str = field(
        default_factory=lambda: os.environ.get(
            "SCRIPTS_MCP_EMBED_MODEL", "BAAI/bge-small-en-v1.5"
        )
    )
    embed_dims: int = field(
        default_factory=lambda: int(os.environ.get("SCRIPTS_MCP_EMBED_DIMS", "384"))
    )
    rerank_model: str = field(
        default_factory=lambda: os.environ.get(
            "SCRIPTS_MCP_RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2"
        )
    )
    min_score: float = field(
        default_factory=lambda: float(os.environ.get("SCRIPTS_MCP_MIN_SCORE", "0.08"))
    )
    agent_min_score: float = field(
        default_factory=lambda: float(os.environ.get("SCRIPTS_MCP_AGENT_MIN_SCORE", "0.42"))
    )
    auto_copy_min_score: float = field(
        default_factory=lambda: float(os.environ.get("SCRIPTS_MCP_AUTO_COPY_MIN_SCORE", "0.6"))
    )
    auto_copy_margin: float = field(
        default_factory=lambda: float(os.environ.get("SCRIPTS_MCP_AUTO_COPY_MARGIN", "0.1"))
    )
    max_code_lines: int = field(
        default_factory=lambda: int(os.environ.get("SCRIPTS_MCP_MAX_CODE_LINES", "400"))
    )
    max_save_lines: int = field(
        default_factory=lambda: int(os.environ.get("SCRIPTS_MCP_MAX_SAVE_LINES", "2000"))
    )
    query_prefix: str = field(
        default_factory=lambda: os.environ.get("SCRIPTS_MCP_QUERY_PREFIX", "")
    )
    ollama_model: str = field(
        default_factory=lambda: os.environ.get("SCRIPTS_MCP_OLLAMA_MODEL", "qwen2.5-coder:7b")
    )
    ollama_host: str = field(
        default_factory=lambda: os.environ.get("SCRIPTS_MCP_OLLAMA_HOST", "http://localhost:11434")
    )
    search_mode: str = field(
        default_factory=lambda: os.environ.get("SCRIPTS_MCP_SEARCH_MODE", "agent")
    )
    curator_backend: str = field(
        default_factory=lambda: os.environ.get("SCRIPTS_MCP_CURATOR_BACKEND", "auto")
    )
    curator_agent_cmd: str | None = field(
        default_factory=lambda: os.environ.get("SCRIPTS_MCP_CURATOR_CMD") or None
    )
    catalog_fallback_limit: int = field(
        default_factory=lambda: int(os.environ.get("SCRIPTS_MCP_CATALOG_LIMIT", "12"))
    )
    models_dir_override: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.db"

    @property
    def library_dir(self) -> Path:
        return self.data_dir / "library"

    @property
    def inbox_dir(self) -> Path:
        return self.data_dir / "inbox"

    @property
    def proposals_dir(self) -> Path:
        return self.data_dir / "proposals"

    @property
    def sessions_dir(self) -> Path:
        return self.data_dir / "state" / "sessions"

    @property
    def state_dir(self) -> Path:
        return self.data_dir / "state"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def models_dir(self) -> Path:
        if self.models_dir_override is not None:
            return self.models_dir_override
        env_models = os.environ.get("SCRIPTS_MCP_MODELS_DIR")
        if env_models:
            return Path(env_models).expanduser().resolve()
        return self.data_dir / "models"

    @property
    def taxonomy_path(self) -> Path:
        return self.data_dir / "taxonomy.yaml"

    def ensure_dirs(self) -> None:
        """Create required runtime directories outside OneDrive."""
        for directory in (
            self.data_dir,
            self.library_dir,
            self.inbox_dir,
            self.proposals_dir,
            self.sessions_dir,
            self.logs_dir,
            self.backups_dir,
            self.models_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
