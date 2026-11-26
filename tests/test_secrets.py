"""Tests for secret scanning (all patterns + false-positive checks)."""

from __future__ import annotations

import pytest

from scripts_mcp.secrets import scan_secrets


@pytest.mark.parametrize(
    ("snippet", "expected_substr"),
    [
        ("OPENAI = 'sk-1234567890abcdefghijklmno'", "OpenAI"),
        ("AWS = 'AKIAIOSFODNN7EXAMPLE'", "AWS"),
        ("GH = 'ghp_123456789012345678901234567890123456'", "GitHub"),
        ("GOOG = 'AIzaSyDaGmWKa4JsXZ-HjGw7ISLn_3namBGt5x0'", "Google"),
        ("SLACK = 'xoxb-1234567890-1234567890-abcdef'", "Slack"),
        ("KEY = '''-----BEGIN RSA PRIVATE KEY-----\nabc'''", "Private Key"),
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
    assert "EXAMPLE" not in dumped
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
