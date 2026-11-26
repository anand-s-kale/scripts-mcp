"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _reuse_cached_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reuse cached fastembed models in ~/.scripts-mcp/models across temp-dir tests."""
    cached = Path.home() / ".scripts-mcp" / "models"
    monkeypatch.setenv("SCRIPTS_MCP_MODELS_DIR", str(cached))
