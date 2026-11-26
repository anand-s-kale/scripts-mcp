"""Ollama JSON-mode LLM client with retry-with-backoff and Pydantic validation."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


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
    """Thin wrapper around ollama.Client returning validated Pydantic JSON models."""

    def __init__(self, model: str, host: str = "http://localhost:11434") -> None:
        self.model = model
        self.host = host
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import ollama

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
        data = json.loads(raw)
        return schema.model_validate(data)
