"""Tests for secret scanning (all patterns + false-positive checks)."""

from __future__ import annotations

import pytest

from scripts_mcp.secrets import scan_secrets


@pytest.mark.parametrize(
    ("snippet", "expected_substr"),
    [
        ("OPENAI = '" + "sk-" + "a" * 24 + "'", "OpenAI"),
        ("AWS = '" + "AKIA" + "0" * 16 + "'", "AWS"),
        ("GH = '" + "ghp_" + "a" * 36 + "'", "GitHub"),
        ("GOOG = '" + "AIza" + "0" * 35 + "'", "Google"),
        ("SLACK = '" + "xoxb-" + "0" * 10 + "-abcdef'", "Slack"),
        ("KEY = '''-----BEGIN " + "RSA PRIVATE KEY-----\nabc'''", "Private Key"),
        ("password = 'supersecretpassword123'", "Hardcoded Password"),
        ("conn = 'Server=localhost;Uid=sa;Password=MyDbPass99!'", "Connection String"),
    ],
)
def test_secret_patterns_detected_without_leaking_value(
    snippet: str, expected_substr: str
) -> None:
    findings = scan_secrets(snippet)
    assert findings, f"Expected secret finding for {expected_substr}"
    assert any(expected_substr.lower() in f.kind.lower() for f in findings)
    # Never include the matched value in the finding payload
    dumped = str([f.model_dump() for f in findings])
    assert "0" * 16 not in dumped
    assert "a" * 24 not in dumped
    assert "supersecretpassword123" not in dumped
    assert "MyDbPass99!" not in dumped


def test_env_lookup_does_not_false_positive() -> None:
    safe_code = (
        "import os\n"
        'password = os.environ["DB_PASSWORD"]\n'
        'api_key = os.getenv("OPENAI_API_KEY", "")\n'
    )
    findings = scan_secrets(safe_code)
    assert findings == []
