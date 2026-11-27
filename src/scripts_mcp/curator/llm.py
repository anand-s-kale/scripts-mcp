"""LLM backends for the curator: AI agent CLIs (default) and optional Ollama."""

from __future__ import annotations

import importlib.util
import json
import re
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from scripts_mcp.config import Config

T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json_payload(raw: str) -> str:
    """Unwrap CLI JSON envelopes, markdown fences, and prose around a JSON object."""
    text = raw.strip()
    if not text:
        return text

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and isinstance(parsed.get("result"), str):
            text = parsed["result"].strip()
    except json.JSONDecodeError:
        pass

    fence_match = _FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    if not (text.startswith("{") or text.startswith("[")):
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    return text


def retry_json_call(max_retries: int = 1, backoff_sec: float = 0.5) -> Callable[..., Any]:
    """Retry a JSON-returning LLM call on invalid JSON or Pydantic validation failure."""

    def decorator(fn: Callable[..., T | None]) -> Callable[..., T | None]:
        def wrapper(*args: Any, **kwargs: Any) -> T | None:
            for attempt in range(max_retries + 1):
                try:
                    return fn(*args, **kwargs)
                except (json.JSONDecodeError, ValidationError, ValueError):
                    if attempt >= max_retries:
                        return None
                    time.sleep(backoff_sec * (2**attempt))
            return None

        return wrapper

    return decorator


class CuratorLLM:
    """Base curator LLM client (Ollama by default) returning validated Pydantic JSON models."""

    def __init__(
        self, model: str = "qwen2.5-coder:7b", host: str = "http://localhost:11434"
    ) -> None:
        self.model = model
        self.host = host
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                import ollama
            except ImportError as exc:
                raise RuntimeError(
                    "Ollama backend requires optional extra: uv sync --extra ollama"
                ) from exc

            self._client = ollama.Client(host=self.host)
        return self._client

    def raw_json_chat(self, prompt: str) -> str:
        """Send a prompt to Ollama requesting JSON output."""
        client = self._get_client()
        resp = client.chat(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            format="json",
        )
        return str(resp["message"]["content"])

    @retry_json_call(max_retries=1, backoff_sec=0.2)
    def complete_json(self, prompt: str, schema: type[T]) -> T | None:
        """Call the model and validate JSON output against a Pydantic schema."""
        raw = self.raw_json_chat(prompt)
        cleaned = extract_json_payload(raw)
        data = json.loads(cleaned)
        return schema.model_validate(data)


class CLIAgentCuratorLLM(CuratorLLM):
    """Curator LLM backed by an installed AI coding agent CLI (uses agent's own quota)."""

    def __init__(
        self,
        backend: str,
        *,
        custom_cmd: str | None = None,
        timeout_sec: int = 120,
    ) -> None:
        super().__init__(model=f"cli:{backend}", host="local-cli")
        self.backend = backend
        self.custom_cmd = custom_cmd
        self.timeout_sec = timeout_sec

    def _build_command(self, prompt: str) -> tuple[list[str], str | None]:
        if self.backend == "claude":
            return (["claude", "-p", "--output-format", "json"], prompt)
        if self.backend == "agy":
            return (["agy", "-p", prompt, "--output-format", "json"], None)
        if self.backend == "codex":
            return (["codex", "exec", "-"], prompt)
        if self.backend == "gemini":
            return (["gemini", "-p", ""], prompt)
        if self.backend == "custom":
            if not self.custom_cmd:
                raise ValueError("SCRIPTS_MCP_CURATOR_CMD must be set for custom backend.")
            return (shlex.split(self.custom_cmd), prompt)
        raise ValueError(f"Unsupported CLI agent backend: {self.backend}")

    def raw_json_chat(self, prompt: str) -> str:
        """Invoke the configured CLI agent non-interactively and return stdout."""
        cmd, stdin_data = self._build_command(prompt)
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_data,
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"CLI agent '{self.backend}' failed: {exc}") from exc
        if proc.returncode != 0 or not proc.stdout.strip():
            raise ValueError(
                f"CLI agent '{self.backend}' exited {proc.returncode}: {proc.stderr.strip()}"
            )
        return proc.stdout


def detect_available_backend() -> str:
    """Detect the first available AI agent CLI or optional Ollama installation."""
    for name in ("claude", "agy", "codex", "gemini"):
        if shutil.which(name) is not None:
            return name
    if importlib.util.find_spec("ollama") is not None:
        return "ollama"
    return "none"


def create_curator_llm(
    config: Config, backend: str | None = None
) -> tuple[CuratorLLM | None, str]:
    """Resolve and instantiate the curator LLM backend for the given Config."""
    chosen = (backend or config.curator_backend or "auto").strip().lower()
    if chosen == "auto":
        chosen = detect_available_backend()
    if chosen == "none":
        return None, "none"
    if chosen == "ollama":
        if importlib.util.find_spec("ollama") is None:
            raise RuntimeError(
                "Ollama backend requires optional extra: uv sync --extra ollama"
            )
        return CuratorLLM(model=config.ollama_model, host=config.ollama_host), "ollama"
    if chosen in ("claude", "agy", "codex", "gemini", "custom"):
        return (
            CLIAgentCuratorLLM(chosen, custom_cmd=config.curator_agent_cmd),
            chosen,
        )
    raise ValueError(f"Unknown curator backend: {chosen}")
