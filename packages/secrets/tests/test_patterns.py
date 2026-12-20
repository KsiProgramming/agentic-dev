import json
from pathlib import Path

import pytest

from agentic_secrets import redact_patterns, redact_patterns_json

FIXTURE = json.loads(
    (
        Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "secret-patterns.json"
    ).read_text(encoding="utf-8")
)


@pytest.mark.parametrize(
    "case", FIXTURE["redacted"], ids=lambda c: c["kind"] + ":" + c["text"][:12]
)
def test_a_token_shape_is_redacted(case: dict[str, str]) -> None:
    out = redact_patterns(case["text"].replace("\r\n", "\n"))
    assert f"[REDACTED:{case['kind']}]" in out
    assert "FAKE" not in out and "0123456789abcdefghij" not in out


@pytest.mark.parametrize("text", FIXTURE["kept"])
def test_a_look_alike_is_kept(text: str) -> None:
    assert redact_patterns(text.replace("\r\n", "\n")) == text.replace("\r\n", "\n")


def test_json_redacts_values_and_keys_and_leaves_other_types() -> None:
    token = "ghp_0123456789abcdefghijABCDEFGHIJ012345"
    out = redact_patterns_json({token: [token, 3, None, {"a": f"x {token}"}]})
    assert token not in json.dumps(out)
    assert out == {
        "[REDACTED:github]": ["[REDACTED:github]", 3, None, {"a": "x [REDACTED:github]"}]
    }
