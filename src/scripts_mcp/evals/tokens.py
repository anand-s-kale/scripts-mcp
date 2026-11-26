"""Token usage evaluation from Claude Code session JSONL transcripts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SessionUsage:
    session_id: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    turns: int

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_creation_tokens
        )


def parse_session_transcript(jsonl_path: Path) -> SessionUsage:
    """Sum token usage across assistant messages in a Claude Code session JSONL."""
    inp = 0
    out = 0
    cache_read = 0
    cache_create = 0
    turns = 0

    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else rec
        if not isinstance(msg, dict):
            continue
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            continue
        turns += 1
        inp += int(usage.get("input_tokens", 0) or 0)
        out += int(usage.get("output_tokens", 0) or 0)
        cache_read += int(usage.get("cache_read_input_tokens", 0) or 0)
        cache_create += int(usage.get("cache_creation_input_tokens", 0) or 0)

    return SessionUsage(
        session_id=jsonl_path.stem,
        input_tokens=inp,
        output_tokens=out,
        cache_read_tokens=cache_read,
        cache_creation_tokens=cache_create,
        turns=turns,
    )


def summarize_transcripts(transcripts_dir: Path) -> str:
    """Summarize all JSONL transcripts in a directory into a Markdown table."""
    files = sorted(transcripts_dir.glob("*.jsonl"))
    lines = [
        "# Token Usage Report",
        "",
        "| Session | Turns | Output Tokens | Input Tokens | Cache Read | Total Tokens |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for f in files:
        u = parse_session_transcript(f)
        lines.append(
            f"| {u.session_id} | {u.turns} | {u.output_tokens} | "
            f"{u.input_tokens} | {u.cache_read_tokens} | {u.total_tokens} |"
        )
    return "\n".join(lines) + "\n"
