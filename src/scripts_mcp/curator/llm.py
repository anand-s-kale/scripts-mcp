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
        if isinstance(parsed, dict):
            for key in ("result", "response"):
                val = parsed.get(key)
                if isinstance(val, str):
                    text = val.strip()
                    break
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


def resolve_cli_executable(name: str) -> str | None:
    """Resolve an executable or Windows .cmd/.bat shim via shutil.which."""
    return shutil.which(name)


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
    """Curator LLM backed by an installed AI coding agent CLI (sandboxed, stdin prompt)."""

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

    def _resolve_exe(self, name: str) -> str:
        resolved = resolve_cli_executable(name)
        return resolved if resolved is not None else name

    def _build_command(self, prompt: str) -> tuple[list[str], str | None]:
        if self.backend == "claude":
            exe = self._resolve_exe("claude")
            return (
                [
                    exe,
                    "-p",
                    "--output-format",
                    "json",
                    "--tools",
                    "",
                    "--permission-mode",
                    "plan",
                ],
                prompt,
            )
        if self.backend == "agy":
            exe = self._resolve_exe("agy")
            return (
                [
                    exe,
                    "-p",
                    prompt,
                    "--output-format",
                    "json",
                    "--mode",
                    "plan",
                    "--sandbox",
                ],
                None,
            )
        if self.backend == "codex":
            exe = self._resolve_exe("codex")
            return ([exe, "exec", "--sandbox", "read-only", "-"], prompt)
        if self.backend == "gemini":
            exe = self._resolve_exe("gemini")
            return ([exe, "-p", "", "--sandbox"], prompt)
        if self.backend == "custom":
            if not self.custom_cmd:
                raise ValueError("SCRIPTS_MCP_CURATOR_CMD must be set for custom backend.")
            parts = shlex.split(self.custom_cmd)
            parts[0] = self._resolve_exe(parts[0])
            return (parts, prompt)
        raise ValueError(f"Unsupported CLI agent backend: {self.backend}")

    def raw_json_chat(self, prompt: str) -> str:
        """Invoke the configured CLI agent non-interactively with prompt on stdin."""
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


class FallbackCuratorLLM(CuratorLLM):
    """Tries ordered curator backends, failing over if one cannot start or errors out."""

    def __init__(self, candidates: list[tuple[str, CuratorLLM]]) -> None:
        first_name = candidates[0][0] if candidates else "none"
        super().__init__(model=f"auto:{first_name}", host="local-cli")
        self.candidates = candidates
        self._failed: set[str] = set()

    def raw_json_chat(self, prompt: str) -> str:
        last_err: Exception | None = None
        for name, backend_llm in self.candidates:
            if name in self._failed:
                continue
            try:
                return backend_llm.raw_json_chat(prompt)
            except (OSError, ValueError, RuntimeError) as exc:
                self._failed.add(name)
                last_err = exc
        raise ValueError(f"All curator backends failed: {last_err}")


def detect_available_backends() -> list[str]:
    """Return available curator backends in priority order."""
    found: list[str] = []
    for name in ("claude", "agy", "codex", "gemini"):
        if resolve_cli_executable(name) is not None:
            found.append(name)
    if importlib.util.find_spec("ollama") is not None:
        found.append("ollama")
    return found


def detect_available_backend() -> str:
    """Detect the first available AI agent CLI or optional Ollama installation."""
    found = detect_available_backends()
    return found[0] if found else "none"


def create_curator_llm(
    config: Config, backend: str | None = None
) -> tuple[CuratorLLM | None, str]:
    """Resolve and instantiate the curator LLM backend for the given Config."""
    chosen = (backend or config.curator_backend or "auto").strip().lower()
    if chosen == "auto":
        available = detect_available_backends()
        if not available:
            return None, "none"
        if len(available) == 1:
            return create_curator_llm(config, backend=available[0])
        candidates: list[tuple[str, CuratorLLM]] = []
        for name in available:
            inst, _ = create_curator_llm(config, backend=name)
            if inst is not None:
                candidates.append((name, inst))
        if not candidates:
            return None, "none"
        return FallbackCuratorLLM(candidates), candidates[0][0]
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
