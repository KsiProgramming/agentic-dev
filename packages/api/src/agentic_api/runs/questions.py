"""Asking a run why (14.4): a question is stored and queued as a worker job, read back while it
runs (poll it, or read its events) and answered with links to the turns of the run it used. The
run is never touched: the question's cost is the workspace's, read with
`GET /workspaces/{id}/question-spend`. Nothing here reads a run's record: the worker does,
through its read-only `run` tools."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.runs.routes import existing_run
from agentic_runtime import Provider
from agentic_store import (
    InvalidTimeZoneError,
    QuestionFinishedError,
    QuestionInProgressError,
    QuestionNotFoundError,
    QuestionSpend,
    RunNotFoundError,
    RunNotStartedError,
    StoredQuestion,
    create_question,
    enqueue_question,
    get_github_user_connection,
    get_provider_settings,
    get_question,
    get_run,
    get_workspace,
    list_question_events,
    list_questions,
    question_spend,
    request_question_cancel,
)

MAX_QUESTION_CHARS = 2_000
MAX_ANCHOR_PATH = 500
MAX_ANCHOR_LINE = 1_000_000

QuestionErrorCode = Literal[
    "question_empty",
    "question_too_long",
    "anchor_invalid",
    "copilot_connection_required",
    "copilot_connection_not_found",
    "copilot_needs_attention",
    "question_in_progress",
    "run_not_started",
    "question_finished",
]
QuestionStatus = Literal["queued", "running", "answered", "failed"]
QuestionFailure = Literal[
    "provider_failed",
    "timed_out",
    "cancelled",
    "tool_limit",
    "run_not_found",
    "internal_error",
    "worker_lost",
]

router = APIRouter(prefix="/runs/{run_id}/questions", tags=["questions"])
spend_router = APIRouter(prefix="/workspaces", tags=["questions"])

Run = Annotated[UUID, Depends(existing_run)]


class QuestionErrorDetail(BaseModel):
    code: QuestionErrorCode
    message: str


class QuestionAnchor(BaseModel):
    """The lines of a file the question is about (1-based, inclusive): told to the agent as data."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=MAX_ANCHOR_PATH)
    start_line: int = Field(ge=1, le=MAX_ANCHOR_LINE)
    end_line: int = Field(ge=1, le=MAX_ANCHOR_LINE)


class QuestionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(description=f"What to ask: at most {MAX_QUESTION_CHARS} characters.")
    anchor: QuestionAnchor | None = Field(
        default=None, description="Lines of a file the question is about (from a hunk's Why)."
    )
    provider: Provider | None = Field(
        default=None,
        description="The first question of a run's conversation picks the provider: this, else "
        "the workspace's default, else Claude. Later questions keep it and ignore this.",
    )
    model: str | None = Field(
        default=None,
        max_length=128,
        description="A model instead of the default. Later questions keep the first one's.",
    )
    copilot_connection_id: UUID | None = Field(
        default=None,
        description="For Copilot: the personal GitHub connection whose subscription is used. "
        "Refused with `422` `copilot_connection_required` or `copilot_connection_not_found`, "
        "or `409` `copilot_needs_attention`, checked as `POST /runs` checks it.",
    )


class QuestionTurn(BaseModel):
    """A turn of the run's record the answer links to: `seq` is the turn's first event, `step`
    the step it belongs to (the console opens that step's Activity at that turn)."""

    seq: int
    step: str


class QuestionUsage(BaseModel):
    """What the question cost, the shape of a run's usage. It belongs to the workspace: the run's
    own cost never includes it."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_usd: float
    cost_complete: bool = Field(
        description="False if some usage had no price: `estimated_usd` is then a lower bound."
    )
    tool_calls: int
    seconds: float
    models: list[str]


class QuestionView(BaseModel):
    id: UUID
    run_id: UUID
    position: int = Field(description="The question's place in the run's conversation, from 1.")
    question: str
    anchor: QuestionAnchor | None
    provider: Provider
    model: str | None
    status: QuestionStatus
    failure: QuestionFailure | None = Field(description="A fixed code; set when `failed`.")
    answer: str | None = Field(
        description="Markdown with `[turn N]` markers, written by a model from the run's record: "
        "show it as sanitised Markdown, never as HTML."
    )
    citations: list[QuestionTurn] = Field(
        description="The cited turns that a tool of the question returned: links are made only "
        "from these, never from the answer's text alone."
    )
    turns_read: list[QuestionTurn] = Field(
        description="The turns the agent opened: what to show when `citations` is empty."
    )
    dropped_citations: int = Field(
        description="Cited turns that no tool returned, left as plain text."
    )
    usage: QuestionUsage | None
    as_of_seq: int | None = Field(description="The record read: the run's events up to this seq.")
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cancel_requested: bool


class QuestionList(BaseModel):
    items: list[QuestionView]


class QuestionEventOut(BaseModel):
    """One agent event of a question: its `type` and the event as the runtime sent it (streamed
    fragments are not kept; tool results are cut)."""

    seq: int
    type: str
    payload: dict[str, JsonValue]
    created_at: datetime


class QuestionEvents(BaseModel):
    items: list[QuestionEventOut]


class QuestionCancelled(BaseModel):
    question_id: UUID
    status: QuestionStatus = Field(description="What it was when the request was recorded.")


class SpendFigures(BaseModel):
    questions: int
    cost_usd: float
    unpriced: int = Field(
        description="Questions whose usage had no price: the cost is a lower bound."
    )


class QuestionSpendView(BaseModel):
    this_month: SpendFigures
    all_time: SpendFigures


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _refused(http_status: int, code: QuestionErrorCode, message: str) -> HTTPException:
    detail = QuestionErrorDetail(code=code, message=message)
    return HTTPException(http_status, detail.model_dump(mode="json"))


def _unprocessable(code: QuestionErrorCode, message: str) -> HTTPException:
    return _refused(status.HTTP_422_UNPROCESSABLE_CONTENT, code, message)


def _conflict(code: QuestionErrorCode, message: str) -> HTTPException:
    return _refused(status.HTTP_409_CONFLICT, code, message)


def _view(q: StoredQuestion) -> QuestionView:
    usage: QuestionUsage | None = None
    if q.usage is not None:
        u: dict[str, Any] = q.usage
        usage = QuestionUsage(
            input_tokens=int(u.get("input_tokens", 0)),
            output_tokens=int(u.get("output_tokens", 0)),
            cache_read_tokens=int(u.get("cache_read_tokens", 0)),
            cache_write_tokens=int(u.get("cache_write_tokens", 0)),
            estimated_usd=float(u.get("cost_usd", 0.0)),
            cost_complete=not u.get("unpriced", False),
            tool_calls=int(u.get("tool_calls", 0)),
            seconds=float(u.get("seconds", 0.0)),
            models=[str(m) for m in u.get("models", [])],
        )
    return QuestionView(
        id=q.id,
        run_id=q.run_id,
        position=q.position,
        question=q.question,
        anchor=QuestionAnchor.model_validate(q.anchor) if q.anchor else None,
        provider="copilot" if q.provider == "copilot" else "claude",
        model=q.model,
        status=q.status,  # pyright: ignore[reportArgumentType]
        failure=q.failure,  # pyright: ignore[reportArgumentType]
        answer=q.answer,
        citations=[QuestionTurn.model_validate(c) for c in q.citations],
        turns_read=[QuestionTurn.model_validate(c) for c in q.turns_read],
        dropped_citations=q.dropped_citations,
        usage=usage,
        as_of_seq=q.as_of_seq,
        created_at=q.created_at,
        started_at=q.started_at,
        finished_at=q.finished_at,
        cancel_requested=q.cancel_requested_at is not None,
    )


async def _workspace_of(request: Request, run_id: UUID) -> UUID:
    run = await get_run(_sessions(request), run_id)
    if run is None:  # `existing_run` has just seen it
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"run {run_id} not found")
    return run.workspace_id


async def _connection(request: Request, workspace_id: UUID, connection_id: UUID | None) -> UUID:
    """The personal connection a Copilot question uses, checked as `POST /runs` checks one."""
    if connection_id is None:
        raise _unprocessable(
            "copilot_connection_required",
            "a question on Copilot needs a personal GitHub connection with a Copilot "
            "subscription; pass `copilot_connection_id`, or ask on Claude",
        )
    info = await get_github_user_connection(_sessions(request), workspace_id, connection_id)
    if info is None:
        raise _unprocessable(
            "copilot_connection_not_found",
            f"the workspace has no personal GitHub connection {connection_id}",
        )
    if info.needs_attention is not None:
        raise _conflict(
            "copilot_needs_attention",
            f"{info.login}'s GitHub connection needs attention ({info.needs_attention}); "
            "connect it again in Settings > Integrations",
        )
    return info.id


async def _provider(
    request: Request, workspace_id: UUID, run_id: UUID, body: QuestionCreate
) -> tuple[str, str | None, UUID | None]:
    """`(provider, model, connection)`: a conversation keeps its first question's provider; the
    first one takes the request's, else the workspace's default, else Claude."""
    sessions = _sessions(request)
    earlier = await list_questions(sessions, workspace_id, run_id)
    if earlier:
        first = earlier[0]
        connection = (
            await _connection(request, workspace_id, first.copilot_connection_id)
            if first.provider == "copilot"
            else None
        )
        return first.provider, first.model, connection
    provider = (
        body.provider or (await get_provider_settings(sessions, workspace_id)).default_provider
    ) or "claude"
    if provider != "copilot":
        return provider, body.model, None
    return (
        provider,
        body.model,
        await _connection(request, workspace_id, body.copilot_connection_id),
    )


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="askRun",
    responses={
        404: {"description": "No run with this id"},
        409: {
            "model": QuestionErrorDetail,
            "description": "`question_in_progress` (one at a time per run), `run_not_started` "
            "or `copilot_needs_attention`",
        },
        422: {
            "model": QuestionErrorDetail,
            "description": "`question_empty`, `question_too_long`, `anchor_invalid`, "
            "`copilot_connection_required` or `copilot_connection_not_found`",
        },
    },
)
async def ask(run_id: Run, body: QuestionCreate, request: Request) -> QuestionView:
    """Ask the run why (14.4): a read-only agent answers from the run's record, as it was when the
    question was claimed, and links the answer to the turns it used. The question is `queued` and
    read back with `GET /runs/{id}/questions/{question_id}` (poll it, or read its `events`). The
    run's conversation is kept: a follow-up is told the earlier questions and answers and keeps
    the first question's provider. The run is not touched and its cost does not change."""
    text = body.question.strip()
    if not text:
        raise _unprocessable("question_empty", "write what you want to know about the run")
    if len(text) > MAX_QUESTION_CHARS:
        raise _unprocessable(
            "question_too_long",
            f"the question is {len(text)} characters; at most {MAX_QUESTION_CHARS}",
        )
    anchor = body.anchor
    if anchor is not None and anchor.end_line < anchor.start_line:
        raise _unprocessable("anchor_invalid", "the anchor ends before it starts")
    workspace_id = await _workspace_of(request, run_id)
    provider, model, connection = await _provider(request, workspace_id, run_id, body)
    try:
        stored = await create_question(
            _sessions(request),
            workspace_id,
            run_id,
            question=text,
            anchor=anchor.model_dump(mode="json") if anchor else None,
            provider=provider,
            model=model,
            copilot_connection_id=connection,
        )
    except QuestionInProgressError as e:
        raise _conflict("question_in_progress", "the run already has a question in progress") from e
    except RunNotStartedError as e:
        raise _conflict(
            "run_not_started", "the run has not started: there is nothing to ask"
        ) from e
    except RunNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"run {run_id} not found") from e
    redis: Redis = request.app.state.redis
    await enqueue_question(redis, stored.id)
    return _view(stored)


@router.get("", operation_id="listRunQuestions", responses={404: {"description": "No such run"}})
async def list_all(run_id: Run, request: Request) -> QuestionList:
    """The run's conversation, in order."""
    workspace_id = await _workspace_of(request, run_id)
    rows = await list_questions(_sessions(request), workspace_id, run_id)
    return QuestionList(items=[_view(q) for q in rows])


async def _question(request: Request, run_id: UUID, question_id: UUID) -> StoredQuestion:
    workspace_id = await _workspace_of(request, run_id)
    found = await get_question(_sessions(request), workspace_id, run_id, question_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"question {question_id} not found")
    return found


@router.get(
    "/{question_id}",
    operation_id="getRunQuestion",
    responses={404: {"description": "No such run or question"}},
)
async def get_one(run_id: Run, question_id: UUID, request: Request) -> QuestionView:
    return _view(await _question(request, run_id, question_id))


@router.get(
    "/{question_id}/events",
    operation_id="listRunQuestionEvents",
    responses={404: {"description": "No such run or question"}},
)
async def events(
    run_id: Run,
    question_id: UUID,
    request: Request,
    after_seq: Annotated[
        int, Query(ge=0, description="Only events after this `seq` (default: all).")
    ] = 0,
) -> QuestionEvents:
    """The agent's events for the question, in order from `seq` 1 with no gaps: its tool calls and
    their results, its message and its usage. Content comes from the run's record and a model:
    show it as text."""
    found = await _question(request, run_id, question_id)
    rows = await list_question_events(
        _sessions(request), found.workspace_id, run_id, question_id, after_seq=after_seq
    )
    return QuestionEvents(
        items=[
            QuestionEventOut(seq=e.seq, type=e.type, payload=e.payload, created_at=e.created_at)
            for e in rows
        ]
    )


@router.post(
    "/{question_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="cancelRunQuestion",
    responses={
        404: {"description": "No such run or question"},
        409: {"model": QuestionErrorDetail, "description": "`question_finished`"},
    },
)
async def cancel(run_id: Run, question_id: UUID, request: Request) -> QuestionCancelled:
    """Ask for the question to be stopped. Its worker stops it within a few seconds and ends it
    `failed` with `cancelled`, keeping what it cost so far. Asking again is accepted."""
    found = await _question(request, run_id, question_id)
    try:
        await request_question_cancel(_sessions(request), found.workspace_id, run_id, question_id)
    except QuestionNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"question {question_id} not found") from e
    except QuestionFinishedError as e:
        raise _conflict("question_finished", str(e)) from e
    return QuestionCancelled(question_id=question_id, status=found.status)  # pyright: ignore[reportArgumentType]


def _figures(spend: QuestionSpend) -> SpendFigures:
    return SpendFigures(
        questions=spend.questions, cost_usd=float(spend.cost_usd), unpriced=spend.unpriced
    )


@spend_router.get(
    "/{workspace_id}/question-spend",
    operation_id="getQuestionSpend",
    responses={
        404: {"description": "No workspace with this id"},
        422: {"description": "`time_zone` is not an IANA zone"},
    },
)
async def spend(
    workspace_id: UUID,
    request: Request,
    time_zone: Annotated[
        str, Query(description="An IANA zone (`Europe/Paris`): the month starts there.")
    ] = "UTC",
) -> QuestionSpendView:
    """What the workspace's questions cost this month and in all (14.4): finished questions,
    their cost and how many had usage with no price. Questions are never part of a run's cost."""
    if await get_workspace(_sessions(request), workspace_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"workspace {workspace_id} not found")
    try:
        month, total = await question_spend(_sessions(request), workspace_id, time_zone)
    except InvalidTimeZoneError as e:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{time_zone!r} is not an IANA time zone"
        ) from e
    return QuestionSpendView(this_month=_figures(month), all_time=_figures(total))


__all__ = ["router", "spend_router"]
