"""The smoke job's result (13.10): `init.sh` of a writer's tree, run by the engine in a job
container with no network, after the module's restore.

The answer is `{status, exit_code, reason, output_tail}`. Reasons are fixed phrases, never the
script's words (lessons 14); the tail is the end of its output, at most `MAX_TAIL` bytes, with
registered secrets and token-shaped strings taken out. It is data, never instructions.
"""

import posixpath
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_secrets import REDACTED, redact

MAX_TAIL = 4096
"""The most bytes of output the result keeps (the end of it)."""

NOT_FOUND_CODE = 97
"""The exit code of the job's wrapper when the script is not in the tree."""

NOT_FOUND = "smoke script not found"
TIMED_OUT = "smoke timed out"

# Runs the script `$1` of the work copy with `sh`. A missing file is its own exit code, so "not
# found" is never read from the script's output.
SMOKE_SCRIPT = f'[ -f "$1" ] || exit {NOT_FOUND_CODE}\nexec sh "$1"\n'

_TOKENS = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{16,}"
    r"|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"\.[A-Za-z0-9_-]{10,})"
)
_BEARER = re.compile(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._~+/=-]{16,}")


class SmokeResult(BaseModel):
    """What running a tree's smoke script found."""

    model_config = ConfigDict(extra="forbid")

    tool: Literal["build.smoke"] = "build.smoke"
    script: str
    status: Literal["passed", "failed", "could_not_run"]
    exit_code: int | None = None
    reason: str | None = Field(default=None, description="A fixed phrase when it did not pass.")
    output_tail: str = Field(default="", description="The end of its output, capped, redacted.")


def smoke_path(script: str) -> str | None:
    """`script` as a plain relative path inside the tree, or `None` if it is anything else."""
    if not script or len(script) > 200 or "\x00" in script or script.startswith("/"):
        return None
    normal = posixpath.normpath(script)
    if normal.startswith("..") or normal in (".", "") or "\\" in script:
        return None
    return normal if re.fullmatch(r"[A-Za-z0-9._/-]+", normal) else None


def clean(text: str) -> str:
    """`text` without registered secrets and token-shaped strings."""
    text = _BEARER.sub(lambda m: f"{m.group(1)} {REDACTED}", _TOKENS.sub(REDACTED, redact(text)))
    return text


def tail_of(stdout: str, stderr: str) -> str:
    """The end of the job's output, at most `MAX_TAIL` bytes, with secrets taken out. The cut is
    made before and after cleaning, so a secret cut in half is never left in the tail."""
    joined = stdout + (("\n" if stdout and stderr else "") + stderr)
    data = joined.encode("utf-8", "replace")
    cut = data[-(MAX_TAIL * 2) :].decode("utf-8", "ignore")
    cleaned = clean(cut).encode("utf-8", "replace")[-MAX_TAIL:]
    return cleaned.decode("utf-8", "ignore")


def smoke_result(
    script: str, exit_code: int, stdout: str, stderr: str, *, timed_out: int
) -> SmokeResult:
    """The result of a finished smoke job from its exit code and output."""
    tail = tail_of(stdout, stderr)
    if exit_code == 0:
        return SmokeResult(script=script, status="passed", exit_code=0, output_tail=tail)
    if exit_code == timed_out:
        return SmokeResult(
            script=script, status="could_not_run", reason=TIMED_OUT, output_tail=tail
        )
    if exit_code == NOT_FOUND_CODE:
        return SmokeResult(script=script, status="could_not_run", reason=NOT_FOUND)
    return SmokeResult(
        script=script,
        status="failed",
        exit_code=exit_code,
        reason=f"smoke failed (exit {exit_code})",
        output_tail=tail,
    )


def could_not_run(script: str, reason: str) -> SmokeResult:
    """A smoke that did not get as far as the script: the restore failed, or nothing was found."""
    return SmokeResult(script=script, status="could_not_run", reason=reason)
