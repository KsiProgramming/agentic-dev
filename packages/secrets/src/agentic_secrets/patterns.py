"""Redaction of token-shaped strings.

`redact` (see `redact.py`) removes the secrets a process holds. A token that sits in repo content or
in a tool's output was never registered, so the run record's readers also pass what they return
through the fixed list below. Each match becomes `[REDACTED:<kind>]`. The list favours shapes that
are unmistakable (a prefix and a long tail) over broad ones, so a SHA, a UUID or `sk-` in prose
stay as they are; `schemas/fixtures/secret-patterns.json` pins both sides."""

import re

from pydantic import JsonValue

# Order matters: a PEM block and an `Authorization` header contain text other kinds would match.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
            r".*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----",
            re.DOTALL,
        ),
    ),
    # A key block cut off before its END line still must not leak.
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*")),
    ("bearer", re.compile(r"(?i)(?<=authorization:\s)bearer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("github", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}")),
    ("github", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}")),
    ("aws", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("slack", re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("atlassian", re.compile(r"\bATATT[A-Za-z0-9_=-]{20,}")),
)


def redact_patterns_counted(text: str) -> tuple[str, int]:
    """`redact_patterns`, and how many strings were replaced."""
    total = 0
    for kind, pattern in SECRET_PATTERNS:
        text, count = pattern.subn(f"[REDACTED:{kind}]", text)
        total += count
    return text, total


def redact_patterns(text: str) -> str:
    """`text` with every token-shaped string replaced by `[REDACTED:<kind>]`."""
    return redact_patterns_counted(text)[0]


def redact_patterns_json(value: JsonValue) -> JsonValue:
    """`redact_patterns` applied to every string (keys included) of a JSON value."""
    if isinstance(value, str):
        return redact_patterns(value)
    if isinstance(value, list):
        return [redact_patterns_json(v) for v in value]
    if isinstance(value, dict):
        return {redact_patterns(k): redact_patterns_json(v) for k, v in value.items()}
    return value
