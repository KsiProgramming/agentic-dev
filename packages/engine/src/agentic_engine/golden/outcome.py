"""What a golden case is judged on (17.1): a plain record of how one run ended. It never holds a
file's content or a finding's message, so recordings keep no repo content.

A part that could not be read is `None`, with the reason in `unread`: it is never an empty
list."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_runtime.findings import Category, Severity

type RunStatus = Literal["completed", "waiting", "failed", "cancelled"]
type TestsStatus = Literal["passed", "failed", "skipped", "error", "absent"]
type Part = Literal["changes", "findings", "pages", "tests"]

MAX_REASON_CHARS = 300


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChangedPath(_Model):
    path: str
    status: str
    old_path: str | None = None


class PageLink(_Model):
    target: str
    resolves: bool


class CitedPath(_Model):
    path: str
    exists: bool


class Page(_Model):
    """A generated Markdown page: what it links to and the repo paths it names."""

    path: str
    links: list[PageLink] = Field(default_factory=list[PageLink])
    cited: list[CitedPath] = Field(default_factory=list[CitedPath])


class OutcomeFinding(_Model):
    """A reported finding without its message."""

    path: str
    line: int | None = None
    category: Category
    severity: Severity
    rule: str
    tool: str
    package: str | None = None


class GoldenUsage(_Model):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = Field(default=None, description="Unset: not priced.")


class Trajectory(_Model):
    """What the run's events count (17.2)."""

    agents: int = 0
    tool_calls: int = 0
    failed_calls: int = 0
    repeated_calls: int = 0
    wasted_calls: int = Field(default=0, description="Failed or repeated; a call counts once.")
    send_backs: int = 0
    unplanned_pauses: int = 0


class GoldenOutcome(_Model):
    status: RunStatus | None = None
    stopped_at: str | None = Field(
        default=None, description="The gate (or step) a waiting or failed run stopped at."
    )
    reason: str | None = Field(default=None, max_length=MAX_REASON_CHARS + 1)
    error: str | None = Field(
        default=None,
        max_length=MAX_REASON_CHARS + 1,
        description="Why the run could not be judged (no provider, clone failed, timeout).",
    )
    changes: list[ChangedPath] | None = None
    findings: list[OutcomeFinding] | None = None
    checks_ran: list[str] = Field(
        default_factory=list[str],
        description="The engines of the findings report's checks that ran (`agent` for a review).",
    )
    checks_failed: list[str] = Field(
        default_factory=list[str],
        description="Checks of the findings report that did not run through: nothing found by "
        "them proves nothing.",
    )
    pages: list[Page] | None = None
    tests: TestsStatus | None = None
    unread: dict[Part, str] = Field(
        default_factory=dict[Part, str], description="Why each unread part could not be read."
    )
    usage: GoldenUsage = Field(default_factory=GoldenUsage)
    seconds: float = 0.0
    trajectory: Trajectory | None = None
    models: list[str] = Field(
        default_factory=list[str], description="The models that served the run's calls."
    )


def short_reason(text: str) -> str:
    """One line, capped: what an outcome keeps of an error message."""
    line = " ".join(text.split())
    return line if len(line) <= MAX_REASON_CHARS else line[:MAX_REASON_CHARS] + "…"
