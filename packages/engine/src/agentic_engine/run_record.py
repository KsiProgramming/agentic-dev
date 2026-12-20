"""The record of a run that is written into the repo (14.5): a pure contract and its builder.

`build_record` turns what the platform knows about a run (`RecordInputs`, plain data with no
database behind it) into a `RunRecord`, `redact_record` removes secrets from it, and `record_files`
gives the two files that land on the `agentic/runs/v1` branch: `runs/<run_id>/record.json` and
`runs/<run_id>/summary.md`. Nothing here reads or writes anything.

What the record holds is metadata: the run, its steps (active time and usage), the gate passes, the
branches with their commit logs, the pull request and the outcome of each checked write. It never
holds secrets, file contents, diffs, agent output or approvers' comments. Only with
`include_prompts` do the steps' instructions and input and the approvers' comments go into
`prompts`, each cut at `MAX_PROMPT_BYTES`.

Active time and waiting time are separate fields everywhere (a duration shown is active time).
Past `MAX_RECORD_BYTES` the steps are cut and `truncated` is true.

`summary.md` is written by the platform: every string an agent or a repo wrote (commit subjects,
step names) goes in a code span, so Markdown, links and HTML in it render as text.
"""

import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_secrets.patterns import redact_patterns
from agentic_secrets.redact import MIN_SECRET_LENGTH, REDACTED

SCHEMA_VERSION = 1
BRANCH = "agentic/runs/v1"
MAX_RECORD_BYTES = 1_000_000
MAX_SUMMARY_BYTES = 64_000
MAX_PROMPT_BYTES = 16_000
MAX_SPAN = 200
"""The longest agent-written string shown in `summary.md` before it is cut."""


RECORD_STEP = "run_record"
"""The hidden step the engine adds at the end of a run that keeps a record (14.5). Its events,
`run_record_pushed`, `run_record_skipped` and `run_record_failed`, carry this node id."""
RECORD_GATE = "run_record.gate"
"""The gate the engine adds before `RECORD_STEP` when no gate of the workflow plans the record (a
report-only run such as Audit). Rejecting it, or letting it expire, ends the run `completed`."""
RECORD_TOOL = "github.pushRunRecord"
RECORD_GATE_TITLE = "Push the run record?"
RECORD_GATE_PROMPT = (
    "The run is done. Approving pushes a short record of it (its steps, gates, writes and cost, "
    "never file contents or agent output) to the `agentic/runs/v1` branch of the repo. "
    "Rejecting ends the run as completed, with no record pushed."
)


def record_folder(run_id: str) -> str:
    """The folder of a run's record on the branch, with its trailing slash."""
    return f"runs/{run_id}/"


def record_path(run_id: str) -> str:
    return f"runs/{run_id}/record.json"


def summary_path(run_id: str) -> str:
    return f"runs/{run_id}/summary.md"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- the record -------------------------------------------------------------------------------


class UsageRecord(_Model):
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usd: str | None = None
    """USD as a decimal string, never a float."""
    cost_complete: bool = True


class RunInfo(_Model):
    id: str
    recorded_at: str
    status: str | None = None
    trigger: str | None = None
    rerun_of: str | None = None
    rerun_from_step: str | None = None
    workflow_ref: str | None = None
    """The `Agentic-Workflow` trailer's value (14.1)."""
    workflow_name: str | None = None
    workflow_version: int | None = None
    template: str | None = None
    provider: str | None = None
    models: list[str] = Field(default_factory=list[str])
    repo: str | None = None
    base: str | None = None
    base_sha: str | None = None


class Totals(_Model):
    active_ms: int = 0
    waiting_ms: int = 0
    """Time spent at gates, apart from `active_ms`."""
    usage: UsageRecord = Field(default_factory=UsageRecord)


class StepRecord(_Model):
    node_id: str
    name: str | None = None
    type: str | None = None
    status: str
    active_ms: int = 0
    usage: UsageRecord = Field(default_factory=UsageRecord)


class EvidenceSummary(_Model):
    checks: dict[str, int] = Field(default_factory=dict[str, int])
    """Number of checks by status (`passed`, `failed`, ...)."""
    sent_back: bool = False


class ReviewSummary(_Model):
    counts: dict[str, int] = Field(default_factory=dict[str, int])
    """Number of findings by severity."""
    blocking: int = 0
    sent_back: bool = False


class GateRecord(_Model):
    node_id: str
    decision: str
    decided_at: str | None = None
    waiting_ms: int = 0
    actor: str = "workspace"
    edited_files: list[str] = Field(default_factory=list[str])
    edit_counts: dict[str, JsonValue] | None = None
    """Line counts only (14.3), never content."""
    selection_count: int | None = None
    evidence: EvidenceSummary | None = None
    review: ReviewSummary | None = None


class CommitRecord(_Model):
    sha: str
    subject: str
    node_id: str | None = None


class BranchRecord(_Model):
    name: str
    head: str | None = None
    version: int | None = None
    commit_log: list[CommitRecord] = Field(default_factory=list[CommitRecord])


class PullRequestRecord(_Model):
    url: str
    number: int | None = None
    head: str | None = None
    base: str | None = None


class WriteCheck(_Model):
    gate: str | None = None
    action: str
    outcome: Literal["as_planned", "differs", "stale"]
    differences: int = 0


class WriteRecord(_Model):
    branches: list[BranchRecord] = Field(default_factory=list[BranchRecord])
    pull_request: PullRequestRecord | None = None
    checks: list[WriteCheck] = Field(default_factory=list[WriteCheck])


class Prompts(_Model):
    """Only with `include_prompts`: what people and agents were told. Each text is cut at 16 KB."""

    steps: dict[str, dict[str, str]] = Field(default_factory=dict[str, dict[str, str]])
    """By node id: `instructions` and `input`."""
    comments: dict[str, str] = Field(default_factory=dict[str, str])
    """Approvers' comments, by gate node id."""


class RunRecord(_Model):
    schema_version: Literal[1] = 1
    truncated: bool = False
    run: RunInfo
    totals: Totals = Field(default_factory=Totals)
    steps: list[StepRecord] = Field(default_factory=list[StepRecord])
    gates: list[GateRecord] = Field(default_factory=list[GateRecord])
    writes: WriteRecord = Field(default_factory=WriteRecord)
    protected_path_attempts: int = 0
    breakers_tripped: int = 0
    prompts: Prompts | None = None


# --- the inputs -------------------------------------------------------------------------------


class StepInput(_Model):
    node_id: str
    name: str | None = None
    type: str | None = None
    status: str
    active_ms: int = 0
    usage: UsageRecord = Field(default_factory=UsageRecord)
    instructions: str | None = None
    input: str | None = None


class ApprovalInput(_Model):
    node_id: str
    decision: str
    decided_at: str | None = None
    waiting_ms: int = 0
    actor: str = "workspace"
    edited_files: list[str] = Field(default_factory=list[str])
    edit_counts: dict[str, JsonValue] | None = None
    selection_count: int | None = None
    comment: str | None = None


class BranchInput(_Model):
    name: str
    head: str | None = None
    version: int | None = None
    commit_log: list[CommitRecord] = Field(default_factory=list[CommitRecord])


class RecordInputs(_Model):
    """What the worker gathers from the database. `events` are the run's event rows as dicts with
    `type`, `node_id` and `payload`; the builder reads from them `evidence_collected`,
    `review_collected`, `write_checked`, `pr_opened`, `protected_path_refused` and
    `breaker_tripped`."""

    run: RunInfo
    totals: Totals = Field(default_factory=Totals)
    steps: list[StepInput] = Field(default_factory=list[StepInput])
    approvals: list[ApprovalInput] = Field(default_factory=list[ApprovalInput])
    branches: list[BranchInput] = Field(default_factory=list[BranchInput])
    events: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])


# --- building -----------------------------------------------------------------------------------


def _cut(text: str, limit: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore")


def _map(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, Mapping) else {}


def _list(value: object) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _payload(event: Mapping[str, Any]) -> dict[str, Any]:
    return _map(event.get("payload"))


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _evidence(event: Mapping[str, Any]) -> EvidenceSummary:
    payload = _payload(event)
    counts: dict[str, int] = {}
    for check in _list(payload.get("checks")):
        status = _map(check).get("status")
        if isinstance(status, str):
            counts[status] = counts.get(status, 0) + 1
    return EvidenceSummary(checks=counts, sent_back=payload.get("sent_back") is True)


def _review(event: Mapping[str, Any]) -> ReviewSummary:
    payload = _payload(event)
    counts = {str(k): v for k, v in _map(payload.get("counts")).items() if isinstance(v, int)}
    return ReviewSummary(
        counts=counts,
        blocking=_int(payload.get("blocking")),
        sent_back=payload.get("sent_back") is True,
    )


def build_record(inputs: RecordInputs, include_prompts: bool = False) -> RunRecord:
    """The record of a run. Pure: no I/O, and the same inputs give the same record. Secrets are not
    removed here (`redact_record`); the size cap is applied (`cap_record`)."""
    evidence: dict[str, EvidenceSummary] = {}
    review: dict[str, ReviewSummary] = {}
    checks: list[WriteCheck] = []
    pull_request: PullRequestRecord | None = None
    protected = 0
    breakers = 0
    for event in inputs.events:
        kind = event.get("type")
        payload = _payload(event)
        gate = payload.get("gate") if isinstance(payload.get("gate"), str) else event.get("node_id")
        gate = gate if isinstance(gate, str) else None
        if kind == "evidence_collected" and gate:
            evidence[gate] = _evidence(event)
        elif kind == "review_collected" and gate:
            review[gate] = _review(event)
        elif kind == "write_checked":
            action = _map(payload.get("plan")).get("action")
            outcome = payload.get("outcome")
            if outcome in ("as_planned", "differs", "stale"):
                checks.append(
                    WriteCheck(
                        gate=gate,
                        action=action if isinstance(action, str) else "unknown",
                        outcome=outcome,
                        differences=len(_list(payload.get("differences"))),
                    )
                )
        elif kind == "pr_opened" and isinstance(payload.get("url"), str):
            number = payload.get("number")
            pull_request = PullRequestRecord(
                url=payload["url"],
                number=number if isinstance(number, int) else None,
                head=payload.get("head") if isinstance(payload.get("head"), str) else None,
                base=payload.get("base") if isinstance(payload.get("base"), str) else None,
            )
        elif kind == "protected_path_refused":
            protected += 1
        elif kind == "breaker_tripped":
            breakers += 1

    gates = [
        GateRecord(
            node_id=a.node_id,
            decision=a.decision,
            decided_at=a.decided_at,
            waiting_ms=a.waiting_ms,
            actor=a.actor,
            edited_files=list(a.edited_files),
            edit_counts=a.edit_counts,
            selection_count=a.selection_count,
            evidence=evidence.get(a.node_id),
            review=review.get(a.node_id),
        )
        for a in inputs.approvals
    ]
    prompts: Prompts | None = None
    if include_prompts:
        prompts = Prompts()
        for step in inputs.steps:
            texts = {
                key: _cut(value, MAX_PROMPT_BYTES)
                for key, value in (("instructions", step.instructions), ("input", step.input))
                if value
            }
            if texts:
                prompts.steps[step.node_id] = texts
        for a in inputs.approvals:
            if a.comment:
                prompts.comments[a.node_id] = _cut(a.comment, MAX_PROMPT_BYTES)

    record = RunRecord(
        run=inputs.run,
        totals=inputs.totals,
        steps=[StepRecord(**s.model_dump(exclude={"instructions", "input"})) for s in inputs.steps],
        gates=gates,
        writes=WriteRecord(
            branches=[BranchRecord(**b.model_dump()) for b in inputs.branches],
            pull_request=pull_request,
            checks=checks,
        ),
        protected_path_attempts=protected,
        breakers_tripped=breakers,
        prompts=prompts,
    )
    return cap_record(record)


# --- redaction and caps ------------------------------------------------------------------------


def _walk(value: object, fn: Callable[[str], str]) -> object:
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_walk(v, fn) for v in cast(list[object], value)]
    if isinstance(value, dict):
        return {fn(k): _walk(v, fn) for k, v in cast(dict[str, object], value).items()}
    return value


def redact_record(record: RunRecord, secrets: Iterable[str] = ()) -> RunRecord:
    """The record with every live secret replaced by `[REDACTED]` and then every token-shaped
    string by `[REDACTED:<kind>]`, on every string, keys included."""
    live = sorted({s for s in secrets if len(s) >= MIN_SECRET_LENGTH}, key=len, reverse=True)

    def clean(text: str) -> str:
        for secret in live:
            text = text.replace(secret, REDACTED)
        return redact_patterns(text)

    dumped = _walk(record.model_dump(mode="json"), clean)
    return RunRecord.model_validate(dumped)


def serialize(record: RunRecord) -> bytes:
    """`record.json`: stable key order, indent 2, a final newline."""
    text = json.dumps(record.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def cap_record(record: RunRecord, limit: int = MAX_RECORD_BYTES) -> RunRecord:
    """The record under `limit` bytes once serialised: the steps are cut from the end (then the
    prompts dropped, as a last resort) and `truncated` is set. Unchanged if it fits."""
    if len(serialize(record)) <= limit:
        return record
    cut = record.model_copy(update={"truncated": True}, deep=True)
    steps = list(cut.steps)
    while steps and len(serialize(cut.model_copy(update={"steps": steps}))) > limit:
        steps = steps[: len(steps) // 2]
    cut = cut.model_copy(update={"steps": steps})
    if len(serialize(cut)) > limit:
        cut = cut.model_copy(update={"prompts": None})
    return cut


# --- summary.md --------------------------------------------------------------------------------


def _span(value: object) -> str:
    """`value` as an inline code span: one line, no backtick inside, cut at `MAX_SPAN`. Whatever
    Markdown, link or HTML it holds renders as the text it is."""
    text = " ".join(str(value).split()).replace("`", "'")
    if len(text) > MAX_SPAN:
        text = text[: MAX_SPAN - 1] + "…"
    return f"`{text}`" if text else "`-`"


def _seconds(ms: int) -> str:
    seconds = round(ms / 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {seconds}s" if minutes else f"{seconds}s"


def _usage(usage: UsageRecord) -> str:
    cost = "unknown cost" if usage.estimated_usd is None else f"${usage.estimated_usd}"
    suffix = "" if usage.cost_complete else " (incomplete)"
    return f"{usage.input_tokens} in / {usage.output_tokens} out tokens, {cost}{suffix}"


_NOTE = "\n\n_Cut: this summary is over its size limit._\n"


def render_summary(record: RunRecord) -> str:
    """The readable Markdown of a record, at most `MAX_SUMMARY_BYTES`."""
    run = record.run
    lines = [f"# Run {_span(run.id)}", ""]
    if record.truncated:
        lines += ["> This record was cut for size: some steps are missing.", ""]
    facts: list[tuple[str, str | None]] = [
        ("Status", run.status),
        ("Recorded", run.recorded_at),
        ("Trigger", run.trigger),
        ("Workflow", run.workflow_name),
        ("Workflow ref", run.workflow_ref),
        ("Template", run.template),
        ("Provider", run.provider),
        ("Models", ", ".join(run.models) or None),
        ("Repo", run.repo),
        ("Base", f"{run.base} @ {run.base_sha}" if run.base and run.base_sha else run.base),
        ("Rerun of", run.rerun_of),
    ]
    for label, value in facts:
        if value:
            lines.append(f"- {label}: {_span(value)}")
    if run.workflow_version is not None:
        lines.append(f"- Workflow version: {run.workflow_version}")
    totals = record.totals
    lines += [
        "",
        "## Time and cost",
        "",
        f"- Active time: {_seconds(totals.active_ms)}",
        f"- Waiting at gates: {_seconds(totals.waiting_ms)}",
        f"- Usage: {_usage(totals.usage)}",
    ]
    if record.steps:
        lines += ["", "## Steps", ""]
        for step in record.steps:
            label = step.name or step.node_id
            lines.append(
                f"- {_span(label)} ({step.status}): {_seconds(step.active_ms)} active, "
                f"{_usage(step.usage)}"
            )
    if record.gates:
        lines += ["", "## Gates", ""]
        for gate in record.gates:
            line = f"- {_span(gate.node_id)}: {gate.decision} by {gate.actor}"
            if gate.waiting_ms:
                line += f", waited {_seconds(gate.waiting_ms)}"
            if gate.edited_files:
                line += f", {len(gate.edited_files)} file(s) edited"
            if gate.evidence:
                line += ", checks " + (
                    ", ".join(f"{n} {s}" for s, n in sorted(gate.evidence.checks.items())) or "none"
                )
            if gate.review:
                line += f", review blocking {gate.review.blocking}"
            lines.append(line)
    writes = record.writes
    if writes.pull_request:
        pr = writes.pull_request
        lines += ["", "## Pull request", "", f"- {_span(pr.url)}"]
        if pr.head or pr.base:
            lines.append(f"- {_span(pr.head or '?')} into {_span(pr.base or '?')}")
    for branch in writes.branches:
        lines += ["", f"## Branch {_span(branch.name)}", ""]
        if branch.head:
            lines.append(f"- Head: {_span(branch.head)}")
        for commit in branch.commit_log:
            lines.append(f"- {_span(commit.sha[:12])} {_span(commit.subject)}")
    if writes.checks:
        lines += ["", "## Writes checked", ""]
        lines += [
            f"- {_span(c.action)}: {c.outcome}"
            + (f" ({c.differences} difference(s))" if c.differences else "")
            for c in writes.checks
        ]
    lines += [
        "",
        "## Counts",
        "",
        f"- Protected-path attempts: {record.protected_path_attempts}",
        f"- Breakers tripped: {record.breakers_tripped}",
    ]
    text = "\n".join(lines) + "\n"
    if len(text.encode("utf-8")) > MAX_SUMMARY_BYTES:
        room = MAX_SUMMARY_BYTES - len(_NOTE.encode("utf-8"))
        text = _cut(text, room)
        text = text[: text.rfind("\n")] + _NOTE
    return text


def record_files(record: RunRecord, secrets: Iterable[str] = ()) -> dict[str, bytes]:
    """The two files of a run's commit, by path: the record redacted and capped, and its summary."""
    final = cap_record(redact_record(record, secrets))
    return {
        record_path(final.run.id): serialize(final),
        summary_path(final.run.id): render_summary(final).encode("utf-8"),
    }
