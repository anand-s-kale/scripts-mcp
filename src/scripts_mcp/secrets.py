"""In-memory secret scanner combining detect-secrets and explicit patterns."""

from __future__ import annotations

import re

from detect_secrets.settings import default_settings, get_plugins

from scripts_mcp.models import SecretFinding

_REGEX_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI API Key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub Token", re.compile(r"ghp_[A-Za-z0-9]{36}")),
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("Slack Token", re.compile(r"xox[baprs]-[A-Za-z0-9-]+")),
    ("Private Key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("Hardcoded Password", re.compile(r"""(?i)\bpassword\s*=\s*(['"])[^'"]+\1""")),
    (
        "Connection String Password",
        re.compile(r"(?i)(?:Server|Host|Data Source|Uid|User(?: ID)?)=.*;\s*Password=[^;\s'\"]+"),
    ),
]


def scan_secrets(content: str) -> list[SecretFinding]:
    """Scan script text for secrets. Never returns or logs matched secret values."""
    findings: list[SecretFinding] = []
    seen: set[tuple[int, str]] = set()

    with default_settings():
        plugins = get_plugins()
        for line_no, line in enumerate(content.splitlines(), start=1):
            for kind, pattern in _REGEX_PATTERNS:
                if pattern.search(line):
                    key = (line_no, kind)
                    if key not in seen:
                        seen.add(key)
                        findings.append(SecretFinding(line=line_no, kind=kind))

            for plugin in plugins:
                for secret in plugin.analyze_line("script", line, line_no):
                    key = (line_no, secret.type)
                    if key not in seen:
                        seen.add(key)
                        findings.append(SecretFinding(line=line_no, kind=secret.type))

    findings.sort(key=lambda f: (f.line, f.kind))
    return findings
