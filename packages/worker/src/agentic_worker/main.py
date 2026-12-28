"""Run worker process: takes runs one at a time and runs them, resuming those other workers lost.

The Redis queue announces new runs; Postgres decides who runs what. A worker claims a run's lease
before running it and renews it while alive (`agentic_store.lease`). Each node's outcome is
checkpointed in Postgres, so when a worker dies its run's lease expires and the next worker that
looks reclaims it and resumes it after its last completed node (AC-8). A stopping worker cancels
its run without ending it and releases the lease, so the run is resumed at once elsewhere.

A run that reaches a gate pauses: it becomes `waiting`, the worker releases it and moves on, and
the run's sandbox is kept. A decision (`POST /runs/{id}/approvals`) queues it again, and the
worker that claims it opens the kept sandbox and continues the run with the decision.

Nothing a completed step committed is lost with a sandbox (12.2). A run's first clone records its
commit (`runs.base_sha`), and every later sandbox of the run is cloned there. Each step that may
commit saves the run's branches whose tip moved to Postgres as git bundles before it is
checkpointed (`SandboxBranchSaver`). A fresh sandbox for a run that saved branches (its worker
died, or the sandbox it kept at a gate is gone) gets them back before the graph resumes, and the
run logs `branches_restored`.

Each run's spec and input are read from Postgres and its events are written back there
(`PostgresEventSink`), where the API streams them. Agents run on the fake runtime unless
`AGENTIC_RUNTIME=claude`, which runs them on Claude with the Claude key stored (encrypted) in the
run's workspace. The key is decrypted when the run starts, used only by that run's Anthropic
client, and redacted from logs and events while it is held. A workspace with no stored key
fails its runs on Claude.

A run with a `repo` gets a sandbox holding a clone of it for its whole duration, and its agents
and tool nodes get the `repo.*` tools: a read-only `repo` MCP server bound to that sandbox,
connected in memory. Each writer node (one whose spec names `repo.write_file` or `repo.commit`)
gets its own worktree on `agent/<run>/<node>` instead, with the write tools.

A run whose repo is on GitHub, in a workspace linked to the platform's GitHub App, is cloned with
an installation token (so private repos work); the token reaches git through its environment and
is redacted from logs meanwhile. If its spec uses `github.*` tools, it also gets the `github` MCP
server: `github.openPR` bundles a writer's branch out of the sandbox, pushes it from this worker
and opens a pull request. The sandbox never holds a credential and has no network.

A run that creates its repo (`github.createRepo`, phase 1.12) has its repo's URL from the start,
but no sandbox until the repo exists: its attempts get only the `github` server, without
`openPR`. Once `github.createRepo` has run, the graph stops (`suspended`) and the worker starts a
new attempt of the run at once, which clones the new repo and goes on.

Every run gets the `artifacts.*` tools, which read its artifacts (4.3). They are stored in
Postgres (`PostgresArtifactStore`), and a run with a sandbox also gets a read-only copy of each
in its `artifacts_dir`, copied again into a fresh sandbox when an attempt starts.
`SANDBOX_BACKEND` picks Docker containers or, where Docker is unavailable, temp directories on
this host (no isolation). With Docker, `SANDBOX_<REGISTRY>_NETWORK` and `SANDBOX_<REGISTRY>_PROXY`
(`NUGET`, `NPM`, `PYPI`) name the egress proxy a restore job for that registry reaches (4.8,
13.2); a registry with either unset has no job network, and its modules are skipped.

With `AGENTIC_GITHUB=fake` (local dev and end-to-end tests, never `AGENTIC_ENV=production`), the
GitHub App is a stand-in: the fake repos (`agentic_github.FAKE_REPOS`, and those it creates)
are cloned from, and pushed to, bare repos under `SANDBOX_LOCAL_ROOT`, and pull requests are only
numbered.

A user can cancel a run (`POST /runs/{id}/cancel`): the worker running it checks every
`CANCEL_POLL_S`, cancels its graph and writes `run_cancelled`; a cancelled run that is claimed
(queued, or paused at a gate) is ended at once, and a sandbox it kept at its gate stays kept.

A run that fails or is cancelled (an expired approval and a policy stop included) keeps its
sandbox for its policy's `sandbox_ttl_s` (12.3): just before its end event is written, the worker
keeps the sandbox and adds `sandbox_kept_until` to the event (`EndKeeper`). Every
`SANDBOX_SWEEP_S`, each worker removes the kept sandboxes past that time
(`agentic_store.remove_expired_sandboxes`) and drops the saved bundles of runs past their
`branch_retention_days` (`drop_old_bundles`). A worker that starts spares kept sandboxes.

A gate waits at most its time to live (phase 11.3). Every `GATE_SWEEP_S`, each worker cancels
the runs whose gate has expired (`agentic_store.expire_gates`) and queues them; they are ended
like a cancelled run, with `run_cancelled` `{reason: "Approval expired", expired: true}`.

Jira trigger webhooks expire after 30 days (phase 7.3). Every `JIRA_WEBHOOK_SWEEP_S`, each worker
renews those that expire within 10 days, registers again those Jira dropped, and prunes old
deliveries (`agentic_jira.renew_jira_webhooks`); two workers never work on one site at once.

Postgres is the queue's source of truth (phase 12.1). A run id popped from Redis by a worker that
died before claiming it is lost from Redis, so when it starts and every `QUEUE_SWEEP_S` each worker
announces again the runs `queued` with no lease for longer than `QUEUE_STALE_S`
(`agentic_store.requeue_stale_runs`). A claimed run whose spec this worker cannot load (one a
newer API wrote) is failed with `UNLOADABLE_SPEC_REASON` and the worker goes on to the next run.

A run executes under the policy it was created with (`StoredRun.policy`). The worker enforces its
wall time: the run's time spent executing so far (`agentic_store.active_seconds`, which leaves out
time paused at a gate) plus this attempt's must stay within `wall_time_s`. Past it, the worker
cancels the graph with the limit, which writes `policy_limit_exceeded` and `run_failed`.
"""

import asyncio
import contextlib
import logging
import os
import signal
import socket
import sys
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from types import FrameType
from typing import Any, Literal
from uuid import UUID

import anthropic
from pydantic import Field, JsonValue, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from agentic_engine.adapt import Adaptation, AdaptationDecision, resolve_adaptation
from agentic_engine.agent import IssueBrief, ReviewBrief, ReviewComment, RunContext, SpecFile
from agentic_engine.artifacts import ArtifactStore
from agentic_engine.branches import BranchSaver
from agentic_engine.events import (
    BRANCHES_RESTORED,
    RUN_CANCELLED,
    RUN_FAILED,
    EventSink,
    RunEvent,
    RunEventLog,
)
from agentic_engine.gate import GateDecision, GateReview
from agentic_engine.graph import (
    BreakerPause,
    Checkpointer,
    StepNotFoundError,
    StepNotReachedError,
    WorkflowRunResult,
    log_policy_stop,
    record_unloadable_run,
    record_unstarted_run,
    rerun_workflow,
    resume_workflow,
    run_workflow,
    steps_before,
    top_level_steps,
)
from agentic_engine.integrate import BranchIntegrator
from agentic_engine.logging import configure_logging
from agentic_engine.policy import PolicyLimitExceeded
from agentic_engine.spec import (
    BUILD_TOOLS,
    SPEC_INPUT_ARTIFACT,
    GateNode,
    LoopNode,
    WorkflowSpec,
    creates_repo,
    iter_nodes,
    node_tools,
    task_writer_orchestrators,
    writer_node_ids,
)
from agentic_github import (
    FAKE_ACCOUNT,
    FakeGithubApp,
    FakeGithubUserAuth,
    GithubApiError,
    GithubApp,
    GithubAppConfig,
    GithubConfigError,
    GithubPlatform,
    GithubUserAuth,
    GithubUserOAuth,
    GithubUserOAuthConfig,
    InstallationNotFoundError,
    ReviewItem,
    auth_env,
    fixture_path,
    repo_full_name,
)
from agentic_github.review import read_review
from agentic_jira import (
    AtlassianApp,
    AtlassianAppConfig,
    FakeAtlassian,
    JiraConfigError,
    JiraPlatform,
    WorkspaceJira,
    check_and_answer,
    renew_jira_webhooks,
)
from agentic_runtime import (
    AgentRuntime,
    ClaudeRuntime,
    ProtectedPaths,
    ReadableWriters,
    ToolExecutor,
)
from agentic_runtime.claude import DEFAULT_MAX_TOKENS, DEFAULT_MAX_TURNS, DEFAULT_MODEL
from agentic_runtime.custom_tools import PinnedCustomTools
from agentic_runtime.fake import FakeRuntime, slow_echo_script
from agentic_runtime.mcp_resources import PinnedResources
from agentic_runtime.prompts import PinnedPrompts
from agentic_runtime.rules import RuleFolders
from agentic_runtime.skills import PinnedSkills
from agentic_sandbox import (
    BranchBundle,
    FakeSandboxManager,
    JobNetwork,
    RepoSource,
    Sandbox,
    SandboxError,
    SandboxManager,
    branch_heads,
    branch_name,
)
from agentic_sandbox.docker_backend import DEFAULT_IMAGE, RegistryEgress
from agentic_secrets import (
    KeyProvider,
    LocalKeyProvider,
    SecretDecryptError,
    SecretsConfigError,
    install_redaction,
    redact_json,
    registered,
)
from agentic_store import (
    ANSWERS_EXPIRED_REASON,
    APPROVAL_EXPIRED_REASON,
    BREAKER_PAUSE_EXPIRED_REASON,
    ConnectionNotFoundError,
    PostgresArtifactStore,
    PostgresEventSink,
    ProviderSettings,
    RerunBranchesError,
    StoredDefinitionDraft,
    StoredDraft,
    StoredEvaluation,
    StoredQuestion,
    StoredRun,
    UnloadableRun,
    active_seconds,
    cancel_reason,
    cancel_requested,
    claim_definition_draft,
    claim_draft,
    claim_evaluation,
    claim_question,
    claim_run,
    connection_secret,
    copy_run_artifacts,
    dequeue_job,
    drop_old_bundles,
    due_evaluations,
    enqueue_evaluation,
    enqueue_run,
    expire_gates,
    forget_case_run,
    get_github_installation,
    get_provider_settings,
    kept_sandbox_run_ids,
    last_started_step,
    latest_branches,
    leased_run_ids,
    load_secret,
    mark_github_user_needs_attention,
    max_event_seq,
    open_checkpointer,
    pending_adaptation,
    pending_breaker_pause,
    pending_decision,
    prune_github_deliveries,
    prune_jira_deliveries,
    reclaim_expired_run,
    record_base_sha,
    release_run,
    remove_expired_sandboxes,
    renew_lease,
    repo_created,
    requeue_stale_definitions,
    requeue_stale_drafts,
    requeue_stale_questions,
    requeue_stale_runs,
    rerun_branches,
    run_ended,
    set_run_jira_brief,
    set_run_pr_review_brief,
    waiting_run_ids,
    waiting_runs,
    workspace_price_table,
)
from agentic_store.prompt_pins import connection_endpoints, connection_kinds
from agentic_store.sink import SANDBOX_KEPT_UNTIL
from agentic_tools.artifacts import open_artifact_tools
from agentic_tools.build import open_build_tools
from agentic_tools.custom import CustomToolExecutor, GuardPolicy, McpSessions
from agentic_tools.github import (
    GithubPublisher,
    GithubTarget,
    PullRequestTarget,
    open_github_tools,
)
from agentic_tools.jira import IssueOut, IssueReadError, open_jira_tools, read_issue
from agentic_tools.repo import WRITE_TOOL_NAMES, open_repo_tools
from agentic_tools.resources import McpResourceTools
from agentic_tools.routing import RunTools
from agentic_tools.scan import open_scan_tools
from agentic_tools.skills import open_skill_tools
from agentic_worker.artifacts import MirroredArtifactStore
from agentic_worker.branches import SandboxBranchSaver
from agentic_worker.copilot import copilot_runtimes, token_loader
from agentic_worker.errors import RunSetupError
from agentic_worker.fake_definitions import DefinitionFakeRuntime
from agentic_worker.fake_scripts import ArchitectFakeRuntime, RepeatingFakeRuntime
from agentic_worker.integrate import SandboxIntegrator
from agentic_worker.mcp import load_prompts, load_resources
from agentic_worker.providers import ProviderRouter, RoutedRuntimes, run_providers
from agentic_worker.repo_profile import ensure_profile, profile_reader
from agentic_worker.review import SandboxGateReview
from agentic_worker.rule_files import rule_context, rule_folders, with_rule_files
from agentic_worker.run_record import StoredRecordSource
from agentic_worker.skills import copy_skills, load_pins
from agentic_worker.why import RunWhy

log = logging.getLogger("agentic_worker")

# The start of a run's `failure_reason` when its stored spec cannot be loaded by this worker.
UNLOADABLE_SPEC_REASON = "this worker cannot load the run's spec"


def _default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


class WorkerSettings(BaseSettings):
    # An empty variable (compose passes `${X:-}`) means unset.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", validate_by_name=True, env_ignore_empty=True
    )

    database_url: str = "postgresql+asyncpg://agentic:agentic@localhost:5432/agentic"
    redis_url: str = "redis://localhost:6379/0"
    # Touched once Redis answers; container healthchecks test for it.
    ready_file: Path | None = None
    # How long one queue poll blocks; bounds how quickly an idle worker sees `stop`.
    queue_poll_s: float = 1.0
    # Pause before each fake runtime event, so a run streams visibly (0 = instant).
    fake_step_delay_s: float = 0.0
    # Which provider runs agent nodes (env `AGENTIC_RUNTIME`).
    runtime: Literal["fake", "claude"] = Field(default="fake", validation_alias="agentic_runtime")
    # The master key that decrypts workspaces' stored keys (a 32-byte file, shared with the API).
    master_key_file: Path | None = None
    claude_model: str = DEFAULT_MODEL
    claude_max_tokens: int = Field(default=DEFAULT_MAX_TOKENS, ge=1)
    claude_max_turns: int = Field(default=DEFAULT_MAX_TURNS, ge=1)
    # Where runs with a repo get their sandbox: Docker containers, or host temp dirs (no isolation).
    sandbox_backend: Literal["docker", "fake"] = "fake"
    sandbox_image: str = DEFAULT_IMAGE
    # The only directory runs may clone local repo paths from; unset allows https URLs only.
    sandbox_local_root: Path | None = None
    # The egress proxy a restore job reaches, one per package registry (4.8, 13.2): the internal
    # Docker network it is on and its URL there. Unset, modules of that registry are skipped
    # ("NuGet restore is not configured").
    sandbox_nuget_network: str | None = None
    sandbox_nuget_proxy: str | None = None
    sandbox_npm_network: str | None = None
    sandbox_npm_proxy: str | None = None
    sandbox_pypi_network: str | None = None
    sandbox_pypi_proxy: str | None = None
    # A job container's limits (a .NET restore or build); the sandbox's own are smaller.
    sandbox_job_memory: str = "2g"
    sandbox_job_cpus: float = Field(default=2.0, gt=0)
    # Names this worker in run leases.
    worker_id: str = Field(default_factory=_default_worker_id, min_length=1, max_length=128)
    # A lease not renewed for this long is expired, and its run is reclaimed by another worker.
    lease_ttl_s: float = Field(default=30.0, gt=0)
    lease_heartbeat_s: float = Field(default=10.0, gt=0)
    # How often a running run is checked for a user's cancel request.
    cancel_poll_s: float = Field(default=1.0, gt=0)
    # How often waiting runs are checked for a gate past its time to live (`expire_gates`).
    gate_sweep_s: float = Field(default=30.0, gt=0)
    # A run `queued` with no lease for this long (since it was queued or last announced) is
    # announced again: its id was lost before a worker claimed it (12.1). The API reads the same
    # variable to call a queued run stalled.
    queue_stale_s: float = Field(default=60.0, gt=0)
    # How often the worker looks for such runs (and once when it starts).
    queue_sweep_s: float = Field(default=15.0, gt=0)
    # How often evaluations are checked for a case run that has stopped or run out of time (17.3).
    evaluation_sweep_s: float = Field(default=2.0, gt=0)
    # How often kept sandboxes past their time to live are removed, and saved bundles past their
    # run's retention dropped (12.3).
    sandbox_sweep_s: float = Field(default=60.0, gt=0)
    # How often the Jira trigger webhooks are renewed before their 30-day expiry, registered
    # again if Jira dropped them, and old deliveries pruned (7.3).
    jira_webhook_sweep_s: float = Field(default=21600.0, gt=0)
    jira_answer_sweep_s: float = Field(default=300.0, gt=0)
    # Claims of one run before it fails instead of being resumed again (a run that kills workers).
    max_attempts: int = Field(default=3, ge=1)
    # The platform's GitHub App (the same settings as the API's). Unset, runs clone GitHub repos
    # anonymously and runs that use `github.*` tools fail.
    github_app_id: int | None = None
    github_app_slug: str | None = None
    github_app_private_key_file: Path | None = None
    # `fake` stands in a local GitHub App for dev and e2e tests (env `AGENTIC_GITHUB`); its repos
    # are bare repos under `sandbox_local_root`.
    github: Literal["app", "fake"] = Field(default="app", validation_alias="agentic_github")
    # `production` refuses the fake GitHub App (env `AGENTIC_ENV`).
    env: Literal["development", "production"] = Field(
        default="development", validation_alias="agentic_env"
    )
    # The deployment's Atlassian OAuth app (the same settings as the API's, 7.1): the `jira.*`
    # tools (7.2) refresh the workspace's grant with it. Unset, runs that use them fail.
    atlassian_client_id: str | None = None
    atlassian_client_secret_file: Path | None = None
    # `fake` stands in a local Atlassian for dev and e2e tests (env `AGENTIC_JIRA`).
    jira: Literal["app", "fake"] = Field(default="app", validation_alias="agentic_jira")
    # Where the web app is served; a Jira comment a run posts links to the run there.
    web_base_url: str | None = None
    # The deployment's OAuth app for personal GitHub connections (the same settings as the API's,
    # 8.2): a run on a person's Copilot refreshes their token with it. Unset, such a run fails with
    # `copilot_not_configured`. `fake` (env `AGENTIC_GITHUB`) stands in a local one.
    github_user_client_id: str | None = None
    github_user_client_secret_file: Path | None = None
    # The model Copilot runs use; `auto` lets Copilot choose.
    copilot_model: str = "auto"


type RuntimeFactory = Callable[[ToolExecutor | None], AgentRuntime]
"""Builds the runtime for one run, given its sandbox's tools (None for a run without a repo)."""

type RunRuntimes = Callable[
    [StoredRun, ToolExecutor | None], AbstractAsyncContextManager[AgentRuntime]
]
"""Opens the runtime for one run, given the run and its sandbox's tools, for as long as the run
lasts; closing it releases what the run held (its provider client and decrypted key)."""

type ClaudeClientFactory = Callable[[SecretStr], anthropic.AsyncAnthropic]


class ConfigError(RuntimeError):
    """The worker settings cannot start a runtime or a sandbox backend."""


def anthropic_client(key: SecretStr) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(api_key=key.get_secret_value())


def build_keys(settings: WorkerSettings) -> KeyProvider | None:
    """The master key provider, if `MASTER_KEY_FILE` is set."""
    if settings.master_key_file is None:
        return None
    try:
        return LocalKeyProvider.from_file(settings.master_key_file)
    except SecretsConfigError as e:
        raise ConfigError(str(e)) from None


def fake_runtime_factory(settings: WorkerSettings) -> RuntimeFactory:
    """The stack's fake agents: they echo their input, fitted to a typed node's schema (6.8), so
    a hub plans and a typed reviewer answers on a stack with no provider. An agent whose
    instructions start with `[fake:repeat-failing-call]` repeats a failing call (13.7, e2e); the
    Flow Architect hands in a canned draft (9.4, e2e)."""
    if settings.fake_step_delay_s > 0:
        delay = settings.fake_step_delay_s
        # Tool calls wait twice as long as a chunk: a live work block stays on screen a while.
        return lambda tools: DefinitionFakeRuntime(
            ArchitectFakeRuntime(
                RepeatingFakeRuntime(
                    FakeRuntime(
                        default=lambda text: slow_echo_script(text, delay),
                        tools=tools,
                        call_delay_s=2 * delay,
                        fit_schemas=True,
                    ),
                    tools,
                ),
                tools,
            ),
            tools,
        )
    return lambda tools: DefinitionFakeRuntime(
        ArchitectFakeRuntime(
            RepeatingFakeRuntime(FakeRuntime(tools=tools, fit_schemas=True), tools), tools
        ),
        tools,
    )


def fixed_runtimes(make_runtime: RuntimeFactory) -> RunRuntimes:
    """Runtimes that hold nothing per run (the fake one, or one given by a test)."""

    @asynccontextmanager
    async def open_runtime(
        _run: StoredRun, tools: ToolExecutor | None
    ) -> AsyncGenerator[AgentRuntime]:
        yield make_runtime(tools)

    return open_runtime


def run_runtimes(
    settings: WorkerSettings,
    sessions: async_sessionmaker[AsyncSession],
    keys: KeyProvider | None,
    make_client: ClaudeClientFactory = anthropic_client,
    github_user: GithubUserAuth | None = None,
) -> RoutedRuntimes:
    """The runtimes this worker's runs use: one `ProviderRouter` per run over Claude (or the
    stack's fake agents) and, for the agents that run on a person's Copilot (8.2, 8.3), that
    person's Copilot. Each is opened when the run first asks for it."""
    base = _provider_runtimes(settings, sessions, keys, make_client)

    async def no_token(run: StoredRun) -> SecretStr:
        raise RunSetupError(
            "copilot_not_configured: this worker has no master key to read a personal GitHub "
            "token (set MASTER_KEY_FILE)"
        )

    async def refused(run: StoredRun) -> None:
        # GitHub refused the person's token inside the run: their connection waits for them.
        assert run.copilot_connection_id is not None
        await mark_github_user_needs_attention(
            sessions, run.workspace_id, run.copilot_connection_id, "unauthorized"
        )

    async def workspace_settings(run: StoredRun) -> ProviderSettings:
        return await get_provider_settings(sessions, run.workspace_id)

    copilot = copilot_runtimes(
        settings,
        token_loader(sessions, keys, github_user) if keys is not None else no_token,
        base,
        refused,
        workspace_settings,
    )

    @asynccontextmanager
    async def open_runtime(
        run: StoredRun, tools: ToolExecutor | None
    ) -> AsyncGenerator[ProviderRouter]:
        async with contextlib.AsyncExitStack() as stack:
            router = ProviderRouter(
                {"claude": lambda: base(run, tools), "copilot": lambda: copilot(run, tools)},
                stack,
            )
            # A run's first attempt will use every provider it resolved to, so a provider that
            # cannot open fails the run before its first step, as one that needs a key always
            # has. A resume opens one only when an agent that is left asks for it.
            if run.attempt <= 1:
                for provider in run_providers(run).providers:
                    await router.runtime(provider)
            yield router

    return open_runtime


def _provider_runtimes(
    settings: WorkerSettings,
    sessions: async_sessionmaker[AsyncSession],
    keys: KeyProvider | None,
    make_client: ClaudeClientFactory,
) -> RunRuntimes:
    """On Claude, each run gets its own client, made with its workspace's key and closed when the
    run's attempt ends."""
    if settings.runtime != "claude":
        return fixed_runtimes(fake_runtime_factory(settings))
    if keys is None:
        raise ConfigError("AGENTIC_RUNTIME=claude needs MASTER_KEY_FILE to read stored keys")
    master = keys

    async def claude_key(run: StoredRun) -> SecretStr:
        try:
            stored = await load_secret(sessions, master, run.workspace_id, "claude")
        except SecretDecryptError:
            raise RunSetupError(
                "the workspace's Claude key cannot be decrypted; store it again"
            ) from None
        if stored is None:
            raise RunSetupError("workspace has no Claude connection")
        return stored

    @asynccontextmanager
    async def open_claude(
        run: StoredRun, tools: ToolExecutor | None
    ) -> AsyncGenerator[AgentRuntime]:
        key = await claude_key(run)
        # Fixed for the attempt; a resumed attempt reads the workspace's prices again.
        prices = await workspace_price_table(sessions, run.workspace_id)
        with registered(key):
            client = make_client(key)
            try:
                yield ClaudeRuntime(
                    client,
                    model=settings.claude_model,
                    max_tokens=settings.claude_max_tokens,
                    max_turns=settings.claude_max_turns,
                    tools=tools,
                    prices=prices,
                )
            finally:
                await client.close()

    return open_claude


def build_github(settings: WorkerSettings) -> GithubPlatform | None:
    """The platform's GitHub App, if its id and slug are set (or the fake one)."""
    if settings.github == "fake":
        if settings.env == "production":
            raise ConfigError("AGENTIC_GITHUB=fake is not allowed with AGENTIC_ENV=production")
        if settings.sandbox_local_root is None:
            raise ConfigError("AGENTIC_GITHUB=fake needs SANDBOX_LOCAL_ROOT, where its repos are")
        return FakeGithubApp(api_base_url="", fixtures_root=settings.sandbox_local_root)
    if settings.github_app_id is None or settings.github_app_slug is None:
        return None
    if settings.github_app_private_key_file is None:
        raise ConfigError("GITHUB_APP_PRIVATE_KEY_FILE must be set with GITHUB_APP_ID")
    try:
        config = GithubAppConfig.from_file(
            settings.github_app_id, settings.github_app_slug, settings.github_app_private_key_file
        )
    except GithubConfigError as e:
        raise ConfigError(str(e)) from None
    return GithubApp(config)


def build_jira(settings: WorkerSettings) -> JiraPlatform | None:
    """The deployment's Atlassian app, if its client id is set (or the fake one). Only token
    refreshes go through it here, so its callback URL is never used."""
    if settings.jira == "fake":
        if settings.env == "production":
            raise ConfigError("AGENTIC_JIRA=fake is not allowed with AGENTIC_ENV=production")
        return FakeAtlassian("")
    if settings.atlassian_client_id is None:
        return None
    if settings.atlassian_client_secret_file is None:
        raise ConfigError("ATLASSIAN_CLIENT_SECRET_FILE must be set with ATLASSIAN_CLIENT_ID")
    try:
        config = AtlassianAppConfig.from_file(
            settings.atlassian_client_id, settings.atlassian_client_secret_file, ""
        )
    except JiraConfigError as e:
        raise ConfigError(str(e)) from None
    return AtlassianApp(config)


def build_github_user(settings: WorkerSettings) -> GithubUserAuth | None:
    """The OAuth app for personal GitHub connections, if its client id is set (or the fake one).
    Only token refreshes go through it here, so its callback URL is never used."""
    if settings.github == "fake":
        if settings.env == "production":
            raise ConfigError("AGENTIC_GITHUB=fake is not allowed with AGENTIC_ENV=production")
        return FakeGithubUserAuth("")
    if settings.github_user_client_id is None:
        return None
    if settings.github_user_client_secret_file is None:
        raise ConfigError("GITHUB_USER_CLIENT_SECRET_FILE must be set with GITHUB_USER_CLIENT_ID")
    try:
        config = GithubUserOAuthConfig.from_file(
            settings.github_user_client_id, settings.github_user_client_secret_file, ""
        )
    except GithubConfigError as e:
        raise ConfigError(str(e)) from None
    return GithubUserOAuth(config)


def fake_github_remote(fixtures: Path) -> Callable[[str], str]:
    """Pushes to the fake GitHub App's repos go to their bare repos under `fixtures`."""
    return lambda full_name: fixture_path(fixtures, full_name).as_uri()


def fake_clone_source(fixtures: Path) -> Callable[[RepoSource], RepoSource]:
    """The fake GitHub App's repos (those of its organisation) are cloned from their bare repos
    under `fixtures`; any other repo from where it is."""

    def source(repo: RepoSource) -> RepoSource:
        full_name = repo_full_name(repo.url)
        if full_name is None or full_name.split("/", 1)[0] != FAKE_ACCOUNT:
            return repo
        return RepoSource(url=str(fixture_path(fixtures, full_name)), ref=repo.ref)

    return source


def registry_egress(settings: WorkerSettings) -> dict[JobNetwork, RegistryEgress]:
    """The package registries a job can reach (4.8, 13.2): each needs both its network and its
    proxy; a registry with either unset is left out, and its modules are skipped."""
    pairs: dict[JobNetwork, tuple[str | None, str | None]] = {
        "nuget": (settings.sandbox_nuget_network, settings.sandbox_nuget_proxy),
        "npm": (settings.sandbox_npm_network, settings.sandbox_npm_proxy),
        "pypi": (settings.sandbox_pypi_network, settings.sandbox_pypi_proxy),
    }
    return {
        registry: RegistryEgress(network, proxy)
        for registry, (network, proxy) in pairs.items()
        if network and proxy
    }


def build_sandboxes(
    settings: WorkerSettings, keep: Collection[str] = frozenset()
) -> SandboxManager:
    """The sandbox backend. For Docker, leftover sandboxes are removed first, except those of the
    run ids in `keep` (runs other workers are running, and runs paused at a gate)."""
    if settings.sandbox_backend == "fake":
        return FakeSandboxManager(local_root=settings.sandbox_local_root)
    import docker
    from docker.errors import DockerException

    from agentic_sandbox.docker_backend import (
        DockerSandboxManager,
        JobLimits,
        sweep_orphans,
    )

    try:
        client = docker.from_env()
        if removed := sweep_orphans(client, keep):
            log.info("removed %d leftover sandbox(es)", removed)
    except DockerException as e:
        raise ConfigError(f"SANDBOX_BACKEND=docker but Docker is not reachable: {e}") from e
    return DockerSandboxManager(
        client,
        image=settings.sandbox_image,
        job_limits=JobLimits(memory=settings.sandbox_job_memory, cpus=settings.sandbox_job_cpus),
        egress=registry_egress(settings),
        local_root=settings.sandbox_local_root,
    )


@dataclass(frozen=True)
class Worker:
    """What a worker runs its runs with."""

    settings: WorkerSettings
    sessions: async_sessionmaker[AsyncSession]
    open_runtime: RunRuntimes
    sandboxes: SandboxManager
    checkpointer: Checkpointer
    github: GithubPublisher | None = None
    # Where a repo's branches are pushed, by `owner/name`; GitHub unless a test points elsewhere.
    github_remote: Callable[[str], str] | None = None
    # Where a run's repo is cloned from; the repo itself unless the fake GitHub App stands in.
    clone_source: Callable[[RepoSource], RepoSource] | None = None
    # The Atlassian app and the master key, for the `jira.*` tools (7.2).
    jira: JiraPlatform | None = None
    keys: KeyProvider | None = None


class AttemptSink:
    """Writes one attempt's events until the worker lets the run go (it is stopping, or another
    worker took the lease). Later events are dropped, so a cancelled attempt does not end the run
    and it stays resumable. Live secrets are redacted from payloads before they are written.
    `before_end` sees a failed or cancelled run's end event first, and may add to it."""

    def __init__(
        self,
        sink: EventSink,
        detached: Callable[[], bool],
        before_end: Callable[[RunEvent], Awaitable[RunEvent]] | None = None,
    ) -> None:
        self._sink = sink
        self._detached = detached
        self._before_end = before_end

    async def emit(self, event: RunEvent) -> None:
        if not self._detached():
            if self._before_end is not None and event.type in KEEPING_ENDS:
                event = await self._before_end(event)
            payload = redact_json(event.payload)
            if payload != event.payload:
                event = event.model_copy(update={"payload": payload})
            await self._sink.emit(event)


KEEPING_ENDS: frozenset[str] = frozenset({RUN_FAILED, RUN_CANCELLED})
"""The end events whose run keeps its sandbox (12.3)."""


class EndKeeper:
    """Keeps the sandbox of a run that fails or is cancelled, for its policy's `sandbox_ttl_s`
    (12.3). `before_end` runs just before the run's end event is written: it keeps the sandbox
    the attempt has open (`sandbox`), or, with none open (a run ended while queued or paused at a
    gate), finds one left on this host from before, and adds `sandbox_kept_until` to the event,
    which the event sink copies to the run. The end event so stays the run's last, and a run
    never reads ended without saying what became of its sandbox."""

    def __init__(self, worker: "Worker", run: StoredRun) -> None:
        self._worker = worker
        self._run = run
        self.sandbox: Sandbox | None = None
        # Saves the writers' uncommitted work from `sandbox` before it is kept.
        self.saver: SandboxBranchSaver | None = None

    async def before_end(self, event: RunEvent) -> RunEvent:
        run = self._run
        if run.repo is None:
            return event
        try:
            if self.sandbox is not None:
                if self.saver is not None:
                    steps = [step.id for step in top_level_steps(run.spec)]
                    ended_in = await last_started_step(self._worker.sessions, run.id, steps)
                    await self.saver.save_uncommitted(ended_in)
                self._worker.sandboxes.keep(run.id)
            elif not await self._worker.sandboxes.exists(run.id):
                return event
        except Exception:
            log.warning("run %s: could not keep its sandbox", run.id, exc_info=True)
            return event
        until = event.created_at + timedelta(seconds=run.policy.sandbox_ttl_s)
        log.info("run %s: sandbox kept until %s", run.id, until.isoformat())
        payload = {**event.payload, SANDBOX_KEPT_UNTIL: until.isoformat()}
        return event.model_copy(update={"payload": payload})


async def process_run(worker: Worker, run: StoredRun, stop: asyncio.Event) -> None:
    """Run a claimed run to its end, renewing its lease meanwhile, then release it. An error is
    logged and the worker carries on with the next run; if the run had started, its `run_failed`
    event is already written. If the lease is lost, the run is left to the worker that has it."""
    lost = asyncio.Event()
    keeper = EndKeeper(worker, run)
    sink = AttemptSink(
        PostgresEventSink(worker.sessions),
        lambda: stop.is_set() or lost.is_set(),
        keeper.before_end,
    )
    if await cancel_requested(worker.sessions, run.id):
        try:
            await _end_cancelled(worker, run, sink)
            log.info("run %s cancelled before it ran", run.id)
        finally:
            await release_run(worker.sessions, run.id, worker.settings.worker_id)
        return
    used = await active_seconds(worker.sessions, run.id)
    began = time.monotonic()
    attempt = asyncio.create_task(_attempts(worker, run, sink, keeper))
    heartbeat = asyncio.create_task(_keep_lease(worker, run.id, lost))
    cancel = asyncio.create_task(_watch_cancel(worker, run.id))
    wall = asyncio.create_task(asyncio.sleep(max(0.0, run.policy.wall_time_s - used)))
    try:
        await asyncio.wait({attempt, heartbeat, cancel, wall}, return_when=asyncio.FIRST_COMPLETED)
        if wall.done() and not attempt.done():
            observed = round(used + time.monotonic() - began)
            over = PolicyLimitExceeded("wall_time_s", run.policy.wall_time_s, observed)
            # As for a cancel, but the graph writes `policy_limit_exceeded` and `run_failed`.
            attempt.cancel(over)  # pyright: ignore[reportArgumentType]
            with contextlib.suppress(asyncio.CancelledError):
                await attempt
            await _end_over_limit(worker, run, sink, over)
            log.info("run %s stopped: %s", run.id, over.reason)
            return
        if cancel.done() and not attempt.done():
            # The sink stays attached, so the graph writes `node_cancelled` and `run_cancelled`.
            attempt.cancel(await cancel_reason(worker.sessions, run.id))
            with contextlib.suppress(asyncio.CancelledError):
                await attempt
            await _end_cancelled(worker, run, sink)
            log.info("run %s cancelled by its user", run.id)
            return
        if not attempt.done():
            log.warning("run %s: lease lost to another worker; dropped", run.id)
            return
        log.info("run %s %s", run.id, attempt.result())
    except asyncio.CancelledError:
        log.info("run %s released for another worker to resume", run.id)
        raise
    except Exception:
        log.exception("run %s crashed", run.id)
    finally:
        heartbeat.cancel()
        cancel.cancel()
        wall.cancel()
        if not attempt.done():
            attempt.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await attempt
        await release_run(worker.sessions, run.id, worker.settings.worker_id)


async def _keep_lease(worker: Worker, run_id: UUID, lost: asyncio.Event) -> None:
    """Renew the run's lease every `lease_heartbeat_s`; returns once it has been lost."""
    settings = worker.settings
    while True:
        await asyncio.sleep(settings.lease_heartbeat_s)
        try:
            held = await renew_lease(
                worker.sessions, run_id, settings.worker_id, settings.lease_ttl_s
            )
        except Exception:
            log.warning("run %s: could not renew its lease", run_id, exc_info=True)
            continue
        if not held:
            lost.set()
            return


async def _watch_cancel(worker: Worker, run_id: UUID) -> None:
    """Return once a user has asked to cancel the run, checking every `cancel_poll_s`."""
    while True:
        await asyncio.sleep(worker.settings.cancel_poll_s)
        try:
            if await cancel_requested(worker.sessions, run_id):
                return
        except Exception:
            log.warning("run %s: could not check for a cancel request", run_id, exc_info=True)


async def _end_cancelled(worker: Worker, run: StoredRun, sink: EventSink) -> None:
    """End a run its user cancelled, or whose gate expired, unless its graph already wrote its
    end: `run_cancelled` with the reason after its last event (a run that never started gets
    `run_started` first), and `expired: true` for an expired gate. A sandbox the run kept at a
    gate stays kept for the run's time to live (`EndKeeper`), then a sweep removes it."""
    if not await run_ended(worker.sessions, run.id):
        reason = await cancel_reason(worker.sessions, run.id)
        last_seq = await max_event_seq(worker.sessions, run.id)
        if last_seq == 0:
            await record_unstarted_run(
                run.spec,
                run.input,
                run_id=run.id,
                sink=sink,
                status="cancelled",
                reason=reason,
            )
        else:
            payload: dict[str, JsonValue] = {"reason": reason}
            if reason in (
                APPROVAL_EXPIRED_REASON,
                ANSWERS_EXPIRED_REASON,
                BREAKER_PAUSE_EXPIRED_REASON,
            ):
                payload["expired"] = True
            await RunEventLog(run.id, sink, next_seq=last_seq + 1).emit(
                RUN_CANCELLED, payload=payload
            )


async def _sweep_gates(worker: Worker, redis: Redis) -> None:
    """Every `gate_sweep_s`, cancel the runs whose gate has expired and queue them, so a worker
    ends them (`_end_cancelled`). Runs as long as the worker does, beside the runs it works."""
    while True:
        try:
            for run_id in await expire_gates(worker.sessions):
                await enqueue_run(redis, run_id)
                log.info("run %s: its approval expired", run_id)
        except Exception:
            log.warning("could not expire waiting gates", exc_info=True)
        await asyncio.sleep(worker.settings.gate_sweep_s)


async def _sweep_evaluations(worker: Worker, redis: Redis) -> None:
    """Every `evaluation_sweep_s`, queue the evaluations whose next step can be taken (17.3): one
    whose case run has stopped or run out of time, or whose step was left behind. It stops the case
    runs past their time and those of ended evaluations: it runs beside the job loop, which may
    be busy with that very run."""
    from agentic_worker.evaluation_jobs import stop_case_run

    while True:
        try:
            due = await due_evaluations(worker.sessions, worker.settings.queue_stale_s)
            for run_id in due.overrun:
                await stop_case_run(worker, redis, run_id)
            for evaluation_id, run_id in due.orphaned:
                await stop_case_run(worker, redis, run_id)
                await forget_case_run(worker.sessions, evaluation_id)
            for evaluation_id in due.evaluations:
                await enqueue_evaluation(redis, evaluation_id)
        except Exception:
            log.warning("the evaluation sweep failed", exc_info=True)
        await asyncio.sleep(worker.settings.evaluation_sweep_s)


async def _sweep_queue(worker: Worker, redis: Redis) -> None:
    """Once at start, then every `queue_sweep_s`, announce again the runs left `queued` with no
    lease past `queue_stale_s` (`requeue_stale_runs`). Runs as long as the worker does."""
    while True:
        try:
            for run_id in await requeue_stale_runs(
                worker.sessions, redis, worker.settings.queue_stale_s
            ):
                log.warning("run %s was queued but never claimed; queued again", run_id)
        except Exception:
            log.warning("could not queue unclaimed runs again", exc_info=True)
        try:
            swept = await requeue_stale_drafts(
                worker.sessions, redis, worker.settings.queue_stale_s
            )
            for draft_id in swept.announced:
                log.warning("draft %s was left unclaimed or abandoned; queued again", draft_id)
            for draft_id in swept.lost:
                log.warning("draft %s lost its worker twice; failed", draft_id)
        except Exception:
            log.warning("could not queue unclaimed drafts again", exc_info=True)
        try:
            asked = await requeue_stale_questions(
                worker.sessions, redis, worker.settings.queue_stale_s
            )
            for question_id in asked.announced:
                log.warning(
                    "question %s was left unclaimed or abandoned; queued again", question_id
                )
            for question_id in asked.lost:
                log.warning("question %s lost its worker twice; failed", question_id)
        except Exception:
            log.warning("could not queue unclaimed questions again", exc_info=True)
        try:
            drafted = await requeue_stale_definitions(
                worker.sessions, redis, worker.settings.queue_stale_s
            )
            for draft_id in drafted.announced:
                log.warning(
                    "definition draft %s was left unclaimed or abandoned; queued again", draft_id
                )
            for draft_id in drafted.lost:
                log.warning("definition draft %s lost its worker twice; failed", draft_id)
        except Exception:
            log.warning("could not queue unclaimed definition drafts again", exc_info=True)
        await asyncio.sleep(worker.settings.queue_sweep_s)


async def _sweep_sandboxes(worker: Worker) -> None:
    """Every `sandbox_sweep_s`, remove the kept sandboxes past their time to live, and drop the
    saved bundles of runs past their retention (12.3). Runs as long as the worker does."""
    while True:
        try:
            for run_id in await remove_expired_sandboxes(worker.sessions, worker.sandboxes.discard):
                log.info("run %s: its kept sandbox was removed", run_id)
        except Exception:
            log.warning("could not remove kept sandboxes", exc_info=True)
        try:
            if dropped := await drop_old_bundles(worker.sessions):
                log.info("dropped %d saved bundle(s) past their run's retention", dropped)
        except Exception:
            log.warning("could not drop old saved bundles", exc_info=True)
        await asyncio.sleep(worker.settings.sandbox_sweep_s)


async def _sweep_answers(worker: Worker, redis: Redis) -> None:
    """Every `jira_answer_sweep_s`, look on the Jira issue of each run waiting for an answer
    (7.9) for one, so a lost webhook only delays the run. A failed check is logged and tried
    again at the next sweep."""
    while True:
        if worker.jira is not None and worker.keys is not None:
            try:
                for waiting in await waiting_runs(worker.sessions):
                    try:
                        if await check_and_answer(
                            worker.sessions, worker.keys, worker.jira, redis, waiting
                        ):
                            log.info(
                                "run %s: an answer arrived on %s", waiting.run_id, waiting.issue_key
                            )
                    except Exception:
                        log.warning("could not check run %s for an answer", waiting.run_id)
            except Exception:
                log.warning("could not check the runs waiting for answers", exc_info=True)
        await asyncio.sleep(worker.settings.jira_answer_sweep_s)


async def _sweep_jira_webhooks(worker: Worker) -> None:
    """Every `jira_webhook_sweep_s`, renew the workspaces' Jira trigger webhooks that expire
    within 10 days, register again those Jira dropped, and prune Jira's and GitHub's (7.6)
    deliveries past their retention (7.3). Renews nothing without an Atlassian app and a master
    key."""
    while True:
        if worker.jira is not None and worker.keys is not None:
            try:
                for workspace_id, site in await renew_jira_webhooks(
                    worker.sessions, worker.keys, worker.jira
                ):
                    if site.state == "failed":
                        log.warning(
                            "jira webhook of workspace %s on %s: %s",
                            workspace_id,
                            site.cloud_id,
                            site.error,
                        )
            except Exception:
                log.warning("could not renew the Jira trigger webhooks", exc_info=True)
        try:
            await prune_jira_deliveries(worker.sessions)
            await prune_github_deliveries(worker.sessions)
        except Exception:
            log.warning("could not prune old webhook deliveries", exc_info=True)
        await asyncio.sleep(worker.settings.jira_webhook_sweep_s)


async def fail_unloadable(worker: Worker, run: UnloadableRun) -> None:
    """End a claimed run whose spec this worker cannot load, with the reason, and release it. A
    run that never started gets `run_started` then `run_failed`; one resumed only `run_failed`
    after its last event. An error is logged, and the worker carries on."""
    reason = f"{UNLOADABLE_SPEC_REASON}: {run.error}"
    log.error("run %s failed: %s", run.id, reason)
    sink = AttemptSink(PostgresEventSink(worker.sessions), lambda: False)
    try:
        last_seq = await max_event_seq(worker.sessions, run.id)
        if last_seq == 0:
            await record_unloadable_run(
                run.input,
                run_id=run.id,
                sink=sink,
                reason=reason,
                workflow_id=run.workflow_id,
                workflow_name=run.workflow_name,
            )
        else:
            await RunEventLog(run.id, sink, next_seq=last_seq + 1).emit(
                RUN_FAILED, payload={"error": reason}
            )
    except Exception:
        log.exception("run %s: could not record its failure", run.id)
    finally:
        await release_run(worker.sessions, run.id, worker.settings.worker_id)


async def _end_over_limit(
    worker: Worker, run: StoredRun, sink: EventSink, over: PolicyLimitExceeded
) -> None:
    """End a run that went over its wall time, unless its graph already wrote its end (it does
    when it was cut off mid-node): `policy_limit_exceeded` and `run_failed` after its last event,
    or, for a run that never started, `run_started` and `run_failed`. Its sandbox is kept for
    its time to live, like any failed run's (`EndKeeper`)."""
    if not await run_ended(worker.sessions, run.id):
        last_seq = await max_event_seq(worker.sessions, run.id)
        if last_seq == 0:
            await record_unstarted_run(
                run.spec, run.input, run_id=run.id, sink=sink, status="failed", reason=over.reason
            )
        else:
            await log_policy_stop(RunEventLog(run.id, sink, next_seq=last_seq + 1), over)


async def _attempts(
    worker: Worker, run: StoredRun, sink: EventSink, keeper: EndKeeper | None = None
) -> str:
    """Run `run`'s attempts while it holds its lease: one, and another each time an attempt
    ends `suspended` (it created its repo, which the next one clones). Returns its status."""
    while (status := await _attempt(worker, run, sink, keeper)) == "suspended":
        log.info("run %s created its repo; continuing in a new attempt", run.id)
    return status


async def _attempt(
    worker: Worker, run: StoredRun, sink: EventSink, keeper: EndKeeper | None = None
) -> str:
    """Start `run`, or resume it if an earlier attempt wrote events; returns its status. A run
    with a repo runs inside a sandbox holding it; one that cannot be opened ends the run. A run
    whose repo it has yet to create has none, and only the `github` tools.

    A run continued after a gate decision opens the sandbox it kept when it paused, so its
    writers' commits are still there; a run that pauses at a gate keeps its sandbox. A fresh
    sandbox is cloned at the run's base commit and gets the branches the run saved back (12.2),
    which the run logs (`branches_restored`) before its graph resumes. While the sandbox is open,
    `keeper` holds it, so a run that fails or is cancelled keeps it (12.3)."""
    last_seq = await max_event_seq(worker.sessions, run.id)
    first = last_seq == 0  # no event yet: the run starts (a restore below writes one)
    decision = await pending_decision(worker.sessions, run.id) if last_seq else None
    # A run a circuit breaker paused goes on (or ends) with its person's decision (13.7).
    pause = await pending_breaker_pause(worker.sessions, run.id) if last_seq else None
    breaker = BreakerPause(pause.node_id, pause.trip, pause.decision) if pause is not None else None
    # So does one waiting for a decision on the Architect's proposal at a checkpoint (9.8): its
    # decision goes to the engine as an `AdaptationDecision`, never as a gate's.
    from agentic_worker.adapt import recorded_decision  # imported here: it builds on `architect`

    proposal = await pending_adaptation(worker.sessions, run.id) if last_seq else None
    adapted = recorded_decision(run, proposal) if proposal is not None else None
    if proposal is not None:
        decision = None
    tries = run.attempt - 1
    if tries >= worker.settings.max_attempts:
        log.warning("run %s: gave up after %d attempts", run.id, tries)
        await _fail(run, sink, last_seq, f"gave up after {tries} attempts")
        return "failed"
    try:
        target = await _github_target(worker, run)
        jira = await _jira_access(worker, run)
        pins = await load_pins(worker.sessions, run)  # the skills its agents are pinned to (15.3)
        prompts = await load_prompts(worker.sessions, run)  # their team prompts (15.9)
        resources = load_resources(run)  # and the MCP resources they are granted
        if resources is None and run_adaptation(run) is not None:
            resources = PinnedResources()  # a revision may grant the first one
        if first:
            run = await _with_issue_brief(worker, run)
            run = await _with_review_brief(worker, run, target)
    except RunSetupError as e:
        log.warning("run %s cannot start: %s", run.id, e)
        await _fail(run, sink, last_seq, str(e))
        return "failed"
    if run.run_record.enabled and target is None:
        # The record is pushed with the workspace's GitHub App installation (14.5).
        log.warning("run %s keeps a record, but its repo has no GitHub installation", run.id)
        run = replace(run, run_record=replace(run.run_record, enabled=False))
    to_create = creates_repo(run.spec.root) and not await repo_created(worker.sessions, run.id)
    async with contextlib.AsyncExitStack() as stack:
        tools: ToolExecutor | None = None
        review: SandboxGateReview | None = None
        integrator: SandboxIntegrator | None = None
        saver: SandboxBranchSaver | None = None
        readable: ReadableWriters | None = None
        protected: ProtectedPaths | None = None
        rules: RuleFolders | None = None
        artifacts: ArtifactStore = PostgresArtifactStore(worker.sessions, run.id)
        mirror_dir: str | None = None
        sandbox: Sandbox | None = None
        if to_create and target is not None:
            assert worker.github is not None  # `_github_target` checked it
            tools = await stack.enter_async_context(
                open_github_tools(worker.github, target, None, run_id=run.id, writers=())
            )
        elif run.repo is not None:
            token = await _clone_token(worker, run.id, target)
            # Only a run that has run before can have saved branches; a rerun from a step starts
            # with the original's as they were before that step (12.4).
            try:
                saved = await _saved_branches(worker, run, last_seq)
            except RerunBranchesError as e:
                log.warning("run %s cannot start from its step: %s", run.id, e)
                await _fail(run, sink, last_seq, f"cannot rerun from the step: {e}")
                return "failed"
            try:
                with registered(token) if token is not None else contextlib.nullcontext():
                    sandbox = await stack.enter_async_context(
                        worker.sandboxes.open(
                            run.id,
                            worker.clone_source(run.repo) if worker.clone_source else run.repo,
                            reuse=decision is not None,
                            git_env=auth_env(token) if token is not None else None,
                            at=run.base_sha,
                            restore=saved,
                        )
                    )
                if keeper is not None:
                    keeper.sandbox = sandbox
                    # Runs before the sandbox closes: the stack unwinds in reverse.
                    stack.callback(setattr, keeper, "sandbox", None)
                if run.base_sha is None:
                    run = replace(run, base_sha=await _record_base(worker, run, sandbox))
            except SandboxError as e:
                log.warning("run %s has no sandbox: %s", run.id, e)
                await _fail(run, sink, last_seq, str(e))
                return "failed"
            if sandbox.restored:
                last_seq = await _log_restored(run, sink, last_seq, sandbox, saved)
            if first and run.rule_files is None:
                run = await with_rule_files(worker.sessions, run, sandbox)
            rules = rule_folders(run)
            mirrored = MirroredArtifactStore(artifacts, sandbox)
            await mirrored.mirror_all()
            artifacts, mirror_dir = mirrored, sandbox.artifacts_dir
            # Entered after the sandbox, so the MCP clients close before the sandbox is destroyed.
            writers = writer_node_ids(run.spec.root, WRITE_TOOL_NAMES)
            tasked = task_writer_orchestrators(run.spec.root, WRITE_TOOL_NAMES)
            carried_from = run.rerun_from
            why = RunWhy(
                worker.sessions,
                run.id,
                run.spec,
                tasked,
                None
                if carried_from is None
                else (carried_from.run_id, steps_before(run.spec, carried_from.node_id)),
            )
            review = SandboxGateReview(sandbox, run.id, writers, tasked, run.workflow_ref, why)
            integrator = SandboxIntegrator(sandbox, run.id, run.workflow_ref)
            saver = SandboxBranchSaver(sandbox, worker.sessions, run.id, tasked, why)
            if keeper is not None:
                keeper.saver = saver
                stack.callback(setattr, keeper, "saver", None)
            # One per attempt: the engine tells it which writers the next step may read, and
            # the repo tools resolve a call's `node` through it (13.1).
            readable = ReadableWriters(lambda node: branch_name(run.id, node))
            # The engine sets its rules and hears each refusal (13.5); the repo tools refuse.
            protected = ProtectedPaths()
            tools = await stack.enter_async_context(
                open_repo_tools(
                    sandbox,
                    run_id=run.id,
                    writers=writers,
                    task_writers=tasked,
                    readable=readable,
                    protected=protected,
                    profile=profile_reader(worker.sessions, run),
                    workflow=run.workflow_ref,
                    rules=rules,
                )
            )
            scanning = await stack.enter_async_context(open_scan_tools(sandbox, readable=readable))
            tools = RunTools([tools, scanning])
            if uses_build(run.spec):
                building = await stack.enter_async_context(
                    open_build_tools(sandbox, readable=readable)
                )
                tools = RunTools([tools, building])
            if target is not None and (uses_github(run.spec) or run.run_record.enabled):
                assert worker.github is not None  # `_github_target` checked it
                record = (
                    StoredRecordSource(worker.sessions, run.id, run.run_record.include_prompts)
                    if run.run_record.enabled
                    else None
                )
                publishing = await stack.enter_async_context(
                    # An orchestrator whose tasks write publishes its integration branch (6.3).
                    open_github_tools(
                        worker.github,
                        target,
                        sandbox,
                        run_id=run.id,
                        writers=writers | tasked,
                        record=record,
                    )
                )
                tools = RunTools([tools, publishing])
        if first and run.rule_files is None:  # no sandbox: only the workspace's rules
            run = await with_rule_files(worker.sessions, run, None)
        reading = await stack.enter_async_context(
            open_artifact_tools(artifacts, mirror_dir=mirror_dir)
        )
        tools = RunTools([tools, reading]) if tools is not None else reading
        if pins is not None:
            if sandbox is not None:
                await copy_skills(sandbox, pins)
            tools = RunTools([tools, open_skill_tools(pins)])
        custom = PinnedCustomTools.from_column(run.custom_tools)
        if custom or resources is not None:
            # One MCP session per connection, shared by the user tools and `resources.read`.
            sessions = McpSessions(GuardPolicy.from_env(), run_id=str(run.id))
            stack.push_async_callback(sessions.aclose)
            if custom:
                tools = RunTools([tools, _custom_tools(worker, run, custom, sessions)])
            if resources is not None:
                tools = RunTools([tools, await _resource_tools(worker, run, resources, sessions)])
        if jira is not None:
            web = worker.settings.web_base_url
            tracker = await stack.enter_async_context(
                open_jira_tools(
                    jira,
                    run_id=run.id,
                    run_url=f"{web.rstrip('/')}/runs/{run.id}" if web else None,
                )
            )
            tools = RunTools([tools, tracker])
        try:
            runtime = await stack.enter_async_context(worker.open_runtime(run, tools))
        except RunSetupError as e:
            log.warning("run %s cannot start: %s", run.id, e)
            await _fail(run, sink, last_seq, str(e))
            return "failed"
        if first and sandbox is not None:
            # Built or reused before the first step, and logged just before the graph starts.
            profiled = await ensure_profile(
                run,
                sandbox,
                worker.sessions,
                runtime,
                run_providers(run),
                sink,
                last_seq,
            )
            last_seq = profiled.last_seq
            run = replace(run, spent=run.spent + profiled.spent)
        result = await _workflow(
            worker,
            run,
            sink,
            last_seq,
            runtime,
            tools,
            decision,
            review,
            artifacts,
            integrator,
            saver,
            first=first,
            readable=readable,
            protected=protected,
            rules=rules,
            skills=pins,
            prompts=prompts,
            resources=resources,
            custom=custom or None,
            breaker=breaker,
            adapted=adapted,
        )
        if result.status == "waiting" and review is not None:  # it has a sandbox
            worker.sandboxes.keep(run.id)
        return result.status


async def _saved_branches(worker: Worker, run: StoredRun, last_seq: int) -> list[BranchBundle]:
    """The branches a fresh sandbox of `run` gets back: its own latest saved ones once it has run
    (12.2), or, for the first attempt of a rerun from a step, the original's as they were before
    that step, with that step's uncommitted work if asked (12.4), or, for a follow-up of a pull
    request review, the original's latest ones, what the pull request holds (7.6). Raises
    `RerunBranchesError`."""
    if last_seq:
        return await latest_branches(worker.sessions, run.id)
    origin = run.rerun_from
    if origin is None:
        return []
    return await rerun_branches(
        worker.sessions,
        origin.run_id,
        run.id,
        steps_before(run.spec, origin.node_id),
        origin.node_id if origin.use_wip else None,
        latest=run.pr_review is not None,
    )


async def _record_base(worker: Worker, run: StoredRun, sandbox: Sandbox) -> str:
    """Record the commit the run's first clone is at, which its later sandboxes are cloned at
    (12.2), and return it. Raises `SandboxError` if git cannot say."""
    heads = await branch_heads(sandbox, branch_name(run.id, ""))
    return await record_base_sha(worker.sessions, run.id, heads.base)


async def _log_restored(
    run: StoredRun, sink: EventSink, last_seq: int, sandbox: Sandbox, saved: list[BranchBundle]
) -> int:
    """Log `branches_restored` for the branches a fresh sandbox got back; returns the new last
    event's seq."""
    heads = {b.branch: b.head_sha for b in saved}
    branches: list[JsonValue] = [
        {"branch": branch, "head": heads[branch]} for branch in sandbox.restored
    ]
    await RunEventLog(run.id, sink, next_seq=last_seq + 1).emit(
        BRANCHES_RESTORED, payload={"branches": branches}
    )
    log.info("run %s: %d saved branch(es) restored", run.id, len(branches))
    return last_seq + 1


def uses_build(spec: WorkflowSpec) -> bool:
    """Whether a node of the spec calls `build.restore` or `build.test` (13.2), is a gate that
    checks a writer's work (13.3) or is a loop that grades one (13.10), which opens a route out of
    the sandbox: the `build` tools are connected only for runs that need them."""
    return any(
        BUILD_TOOLS.intersection(node_tools(node))
        or (isinstance(node, GateNode) and node.evidence is not None)
        or (isinstance(node, LoopNode) and node.features is not None)
        for _, node in iter_nodes(spec.root)
    )


def uses_github(spec: WorkflowSpec) -> bool:
    """Whether a node of `spec` names a `github.*` tool."""
    return any(
        tool.startswith("github.") for _, node in iter_nodes(spec.root) for tool in node_tools(node)
    )


def uses_jira(spec: WorkflowSpec) -> bool:
    """Whether a node of `spec` names a `jira.*` tool (7.2)."""
    return any(
        tool.startswith("jira.") for _, node in iter_nodes(spec.root) for tool in node_tools(node)
    )


async def _jira_access(worker: Worker, run: StoredRun) -> WorkspaceJira | None:
    """The run's workspace's Jira, if the run uses `jira.*` tools. Raises `RunSetupError` when
    this worker cannot reach Atlassian or the workspace's Jira connection cannot be used (it was
    disconnected or needs attention since the run was started)."""
    if not uses_jira(run.spec):
        return None
    if worker.jira is None or worker.keys is None:
        raise RunSetupError(
            "Jira is not configured on this worker (ATLASSIAN_CLIENT_ID and MASTER_KEY_FILE)"
        )
    access = WorkspaceJira(worker.sessions, worker.keys, worker.jira, run.workspace_id)
    connection = await access.connection()
    if connection is None:
        raise RunSetupError("jira_not_connected: the workspace has no Jira connection")
    if connection.needs_attention:
        raise RunSetupError(
            "needs_attention: the workspace's Jira connection needs attention; reconnect it in "
            "Settings > Integrations"
        )
    return access


async def _with_issue_brief(worker: Worker, run: StoredRun) -> StoredRun:
    """`run` with the brief of the Jira issue a trigger started it on (7.4), read through the
    same reader as `jira.getIssue` and stored on the run, so its resumes, and a rerun from one of
    its steps, tell every agent the same issue. Read once, before the run's first step; a run
    with no issue, or whose brief is already stored, is returned as it is. Raises
    `RunSetupError` with the tool's fixed code (`jira_not_connected`, `needs_attention`,
    `project_not_allowed`, `issue_not_found`, `jira_unavailable`, ...)."""
    issue = run.jira_issue
    if issue is None or run.jira_brief is not None:
        return run
    if worker.jira is None or worker.keys is None:
        raise RunSetupError(
            "jira_unavailable: Jira is not configured on this worker (ATLASSIAN_CLIENT_ID and "
            "MASTER_KEY_FILE)"
        )
    access = WorkspaceJira(worker.sessions, worker.keys, worker.jira, run.workspace_id)
    cloud_id = issue.get("cloud_id")
    try:
        read = await read_issue(
            access, str(issue.get("key", "")), str(cloud_id) if cloud_id else None
        )
    except IssueReadError as e:
        raise RunSetupError(str(e)) from None
    stored = await set_run_jira_brief(
        worker.sessions, run.id, issue_brief(read).model_dump(mode="json")
    )
    log.info("run %s: read its Jira issue %s", run.id, read.key)
    return replace(run, jira_brief=stored)


def issue_brief(issue: IssueOut) -> IssueBrief:
    """What every agent of a Jira-triggered run is told about its issue (7.4)."""
    return IssueBrief(
        key=issue.key,
        url=issue.url,
        project=issue.project,
        type=issue.type,
        status=issue.status,
        summary=issue.summary,
        labels=tuple(issue.labels),
        components=tuple(issue.components),
        acceptance_criteria=issue.mapped.acceptance_criteria,
        story_points=issue.mapped.story_points,
        description=issue.description,
    )


async def _github_target(worker: Worker, run: StoredRun) -> GithubTarget | None:
    """Where the run's repo is on GitHub and through which installation, if it is on GitHub and
    its workspace is linked to the platform's GitHub App. Raises `RunSetupError` if the run uses
    `github.*` tools and has no such target."""
    needed = uses_github(run.spec)
    full_name = repo_full_name(run.repo.url) if run.repo is not None else None
    if full_name is None or worker.github is None:
        if needed and worker.github is None:
            raise RunSetupError("the GitHub App is not configured on this worker")
        if needed:
            raise RunSetupError("the run's repo is not on GitHub")
        return None
    installation = await get_github_installation(worker.sessions, run.workspace_id)
    if installation is None:
        if needed:
            raise RunSetupError("workspace has no GitHub connection")
        return None
    assert run.repo is not None
    return GithubTarget(
        installation_id=installation,
        full_name=full_name,
        base=run.repo.ref,
        remote_url=worker.github_remote(full_name) if worker.github_remote else None,
        run_created_at=run.created_at,
        review=_review_target(worker, run),
        workflow=run.workflow_ref,
        run_url=(
            f"{worker.settings.web_base_url.rstrip('/')}/runs/{run.id}"
            if worker.settings.web_base_url
            else None
        ),
    )


def _review_target(worker: Worker, run: StoredRun) -> PullRequestTarget | None:
    """Where a follow-up of a pull request review publishes (7.6): onto that pull request."""
    review = run.pr_review
    if review is None:
        return None
    web = worker.settings.web_base_url
    return PullRequestTarget(
        number=int(str(review["number"])),
        url=str(review["pr_url"]),
        head_branch=str(review["head_branch"]),
        after_sha=str(review["after_sha"]),
        author=str(review.get("author") or ""),
        run_url=f"{web.rstrip('/')}/runs/{run.id}" if web else None,
    )


async def _with_review_brief(
    worker: Worker, run: StoredRun, target: GithubTarget | None
) -> StoredRun:
    """`run` with the review of the pull request it follows up (7.6), read once before its first
    step and stored, so its resumes tell every agent the same review. First the pull request's
    head must still be the commit the run before pushed: else someone else pushed to it, and the
    run fails `pr_head_moved` before doing anything. A run that is not a follow-up, or whose
    brief is stored already, is returned as it is. Raises `RunSetupError`."""
    review = run.pr_review
    if review is None or run.pr_review_brief is not None:
        return run
    if worker.github is None or target is None:
        raise RunSetupError("the run follows up a pull request, but GitHub is not reachable")
    number = int(str(review["number"]))
    try:
        pull = await worker.github.pull_request(target.installation_id, target.full_name, number)
        if pull is None or not pull.is_open:
            raise RunSetupError(f"pr_closed: pull request #{number} is closed")
        if pull.head_sha != review.get("after_sha"):
            raise RunSetupError(
                f"pr_head_moved: pull request #{number} is no longer at the commit the run "
                "before pushed; someone else pushed to it"
            )
        after = review.get("after_at")
        read = await read_review(
            worker.github,
            target.installation_id,
            target.full_name,
            number,
            after=datetime.fromisoformat(after) if isinstance(after, str) else None,
            trigger_kind=str(review.get("kind")),
            trigger_id=int(str(review.get("comment_id"))),
        )
    except (GithubApiError, InstallationNotFoundError) as e:
        raise RunSetupError(
            f"github_unavailable: cannot read pull request #{number}: {e}"
        ) from None
    brief = ReviewBrief(
        pr_url=str(review["pr_url"]),
        number=number,
        author=str(review.get("author") or ""),
        request=_review_comment(read.trigger) if read.trigger is not None else None,
        comments=tuple(_review_comment(item) for item in read.items),
    )
    stored = await set_run_pr_review_brief(worker.sessions, run.id, brief.model_dump(mode="json"))
    log.info("run %s: read the review of pull request #%d", run.id, number)
    return replace(run, pr_review_brief=stored)


def _review_comment(item: ReviewItem) -> ReviewComment:
    kind = item.kind if item.kind in ("issue_comment", "review", "review_comment") else "review"
    return ReviewComment(
        kind=kind,  # pyright: ignore[reportArgumentType]
        author=item.author,
        body=item.body,
        url=item.url,
        created_at=item.created_at,
        path=item.path,
        line=item.line,
        diff_hunk=item.diff_hunk,
    )


async def _clone_token(
    worker: Worker, run_id: UUID, target: GithubTarget | None
) -> SecretStr | None:
    """An installation token to clone the run's repo with (private repos need one), or `None`
    to clone anonymously: the repo is not on GitHub, or no token could be had (the clone then
    works for public repos only)."""
    if target is None:
        return None
    return await installation_token_for(worker, run_id, target.installation_id, target.full_name)


async def installation_token_for(
    worker: Worker, subject: UUID, installation_id: int, full_name: str
) -> SecretStr | None:
    """An installation token to read `full_name` with, or `None` to read it anonymously."""
    if worker.github is None:
        return None
    if isinstance(worker.github, FakeGithubApp) and full_name.split("/", 1)[0] != FAKE_ACCOUNT:
        # The fake App's token is not GitHub's, which refuses it even for a public repo (17.1).
        return None
    try:
        return await worker.github.installation_token(installation_id)
    except (GithubApiError, InstallationNotFoundError) as e:
        log.warning("%s: no GitHub token for the clone (%s); cloning anonymously", subject, e)
        return None


def run_context(run: StoredRun) -> RunContext | None:
    """What every agent of `run` is told about it: the repository it works on, by its
    `owner/name` when it is on GitHub, else its URL, what the person who started it asked for
    (its input, 6.8), the Jira issue a trigger started it on, once read (7.4), and, for a
    follow-up, the review of its pull request (7.6), and the spec file it was given (7.7), in
    place of its request."""
    spec = run_spec_file(run)
    # A spec file run's input is only the file's name: the file itself is what it asks for.
    request = run.input if run.input.strip() and spec is None else None
    issue = IssueBrief.model_validate(run.jira_brief) if run.jira_brief is not None else None
    review = (
        ReviewBrief.model_validate(run.pr_review_brief) if run.pr_review_brief is not None else None
    )
    rules = rule_context(run)
    if run.repo is None:
        if request or issue or review or spec or rules.workspace:
            return RunContext(
                request=request,
                issue=issue,
                review=review,
                spec=spec,
                rules=rules.root,
                workspace_rules=rules.workspace,
            )
        return None
    return RunContext(
        repo=repo_full_name(run.repo.url) or run.repo.url,
        repo_url=run.repo.url,
        request=request,
        issue=issue,
        spec=spec,
        review=review,
        rules=rules.root,
        workspace_rules=rules.workspace,
    )


def run_spec_file(run: StoredRun) -> SpecFile | None:
    """The spec file `run` was given (7.7), as its agents are told it."""
    stored = run.spec_file
    if stored is None:
        return None
    return SpecFile.model_validate(
        {key: stored.get(key) for key in ("source", "name", "path", "text")}
    )


def run_inputs(run: StoredRun) -> dict[str, str] | None:
    """The run artifacts `run` is given from its input (7.7): its spec file as
    `spec-input.md`."""
    spec = run_spec_file(run)
    return {SPEC_INPUT_ARTIFACT: spec.text} if spec is not None else None


def run_adaptation(run: StoredRun) -> Adaptation | None:
    """How `run` may be adapted at checkpoints (9.8), or `None` when it may not: the workspace's
    switch frozen on the run (`policy.adapt_runs`, overridden by the workflow's `adapt`), narrowed
    to the workflow's checkpoints."""
    resolved = resolve_adaptation(run.spec, run.policy)
    if not resolved.enabled or not resolved.checkpoints:
        return None
    return Adaptation(
        checkpoints=resolved.checkpoints,
        plan_baselines=run.plan_baselines or {},
        budget_usd=run.policy.budget_usd,
    )


async def _workflow(
    worker: Worker,
    run: StoredRun,
    sink: EventSink,
    last_seq: int,
    runtime: AgentRuntime,
    tools: ToolExecutor | None,
    decision: GateDecision | None = None,
    review: GateReview | None = None,
    artifacts: ArtifactStore | None = None,
    integrator: BranchIntegrator | None = None,
    saver: BranchSaver | None = None,
    *,
    first: bool | None = None,
    readable: ReadableWriters | None = None,
    protected: ProtectedPaths | None = None,
    rules: RuleFolders | None = None,
    skills: PinnedSkills | None = None,
    prompts: PinnedPrompts | None = None,
    resources: PinnedResources | None = None,
    custom: PinnedCustomTools | None = None,
    breaker: BreakerPause | None = None,
    adapted: AdaptationDecision | None = None,
) -> WorkflowRunResult:
    """Start or resume the run's graph (`_graph`), then decide each adaptation checkpoint it
    pauses at, in this attempt (9.8): the Architect is asked, and the run goes on in place with
    the decision (a revision of its spec, or none), or waits for a person's. A run an earlier
    attempt left at a checkpoint continues with `adapted`, the decision recorded for it. Without
    adaptation on, this is `_graph` and nothing else."""
    from agentic_worker.adapt import Adapted, adapt_at_checkpoint

    adaptation = run_adaptation(run)
    result = await _graph(
        worker, run, sink, last_seq, runtime, tools, decision, review, artifacts, integrator,
        saver, first=first, readable=readable, protected=protected, rules=rules, skills=skills,
        prompts=prompts, resources=resources, custom=custom, breaker=breaker,
        adaptation=adaptation, adapted=adapted,
    )  # fmt: skip
    while adaptation is not None and result.status == "waiting" and result.checkpoint is not None:
        outcome = await adapt_at_checkpoint(worker, run, sink, result, adaptation)
        if not isinstance(outcome, Adapted):
            return result  # a person decides: `gate_waiting` is written
        revision = run.spec_revision + (1 if outcome.decision.outcome == "applied" else 0)
        run = replace(
            run,
            spec=outcome.spec,
            spec_revision=revision,
            adaptations=run.adaptations + (1 if outcome.decision.outcome == "applied" else 0),
        )
        # The revision decides what its agents are told and may read (15.9).
        prompts = await load_prompts(worker.sessions, run)
        if resources is not None:
            resources.replace(load_resources(run))
        result = await _graph(
            worker, run, sink, await max_event_seq(worker.sessions, run.id), runtime, tools,
            None, review, artifacts, integrator, saver, first=False, readable=readable,
            protected=protected, rules=rules, skills=skills, custom=custom,
            prompts=prompts, resources=resources, adaptation=adaptation, adapted=outcome.decision,
        )  # fmt: skip
    return result


async def _graph(
    worker: Worker,
    run: StoredRun,
    sink: EventSink,
    last_seq: int,
    runtime: AgentRuntime,
    tools: ToolExecutor | None,
    decision: GateDecision | None = None,
    review: GateReview | None = None,
    artifacts: ArtifactStore | None = None,
    integrator: BranchIntegrator | None = None,
    saver: BranchSaver | None = None,
    *,
    first: bool | None = None,
    readable: ReadableWriters | None = None,
    protected: ProtectedPaths | None = None,
    rules: RuleFolders | None = None,
    skills: PinnedSkills | None = None,
    prompts: PinnedPrompts | None = None,
    resources: PinnedResources | None = None,
    custom: PinnedCustomTools | None = None,
    breaker: BreakerPause | None = None,
    adaptation: Adaptation | None = None,
    adapted: AdaptationDecision | None = None,
) -> WorkflowRunResult:
    """Start or resume the run's graph: start it when it has no event before this attempt
    (`first`, else `last_seq == 0`), from a step of another run if it is a rerun from a step
    (12.4). Tool nodes call `tools`, the executor agents use too. A
    run paused at a gate continues with `decision`, and its gates show and edit the writers'
    branches through `review`, and its orchestrators merge their tasks' branches through
    `integrator` (6.3). A run a circuit breaker paused continues with `breaker`, its person's
    decision (13.7). Its branches are saved through `saver` (12.2). Its artifacts go to
    `artifacts`. A run with a budget counts what
    its earlier attempts spent (`runs.estimated_usd` when it was claimed)."""
    if first is None:
        first = last_seq == 0
    if first and run.rerun_from is not None:
        origin = run.rerun_from
        log.info("run %s started from step %s of %s", run.id, origin.node_id, origin.run_id)

        async def copy_artifacts(versions: dict[str, int]) -> None:
            await copy_run_artifacts(worker.sessions, origin.run_id, run.id, versions)

        try:
            return await rerun_workflow(
                run.spec,
                runtime,
                run.input,
                run_id=run.id,
                source_run=origin.run_id,
                from_node=origin.node_id,
                sink=sink,
                checkpointer=worker.checkpointer,
                next_seq=last_seq + 1,
                tools=tools,
                policy=run.policy,
                spent=run.spent,
                review=review,
                artifacts=artifacts,
                integrator=integrator,
                context=run_context(run),
                inputs=run_inputs(run),
                saver=saver,
                on_seeded=copy_artifacts,
                providers=run_providers(run),
                readable=readable,
                protected=protected,
                rules=rules,
                skills=skills,
                prompts=prompts,
                resources=resources,
                custom=custom,
                cost_baselines=run.cost_baselines,
                run_record=run.run_record.enabled,
            )
        except (StepNotFoundError, StepNotReachedError) as e:
            log.warning("run %s cannot start from its step: %s", run.id, e)
            await _fail(run, sink, last_seq, f"cannot rerun from the step: {e}")
            return WorkflowRunResult(
                run_id=run.id, status="failed", text="", order=[], results={}, usage=None
            )
    if first:
        log.info("run %s started", run.id)
        return await run_workflow(
            run.spec,
            runtime,
            run.input,
            run_id=run.id,
            sink=sink,
            checkpointer=worker.checkpointer,
            tools=tools,
            policy=run.policy,
            spent=run.spent,
            review=review,
            artifacts=artifacts,
            integrator=integrator,
            context=run_context(run),
            saver=saver,
            inputs=run_inputs(run),
            providers=run_providers(run),
            readable=readable,
            protected=protected,
            rules=rules,
            skills=skills,
            prompts=prompts,
            resources=resources,
            custom=custom,
            cost_baselines=run.cost_baselines,
            next_seq=last_seq + 1,
            adaptation=adaptation,
            run_record=run.run_record.enabled,
        )
    log.info("run %s resumed (attempt %d)", run.id, run.attempt)
    return await resume_workflow(
        run.spec,
        runtime,
        run.input,
        run_id=run.id,
        sink=sink,
        checkpointer=worker.checkpointer,
        next_seq=last_seq + 1,
        attempt=run.attempt,
        tools=tools,
        decision=decision,
        policy=run.policy,
        spent=run.spent,
        review=review,
        artifacts=artifacts,
        integrator=integrator,
        context=run_context(run),
        saver=saver,
        inputs=run_inputs(run),
        providers=run_providers(run),
        readable=readable,
        protected=protected,
        rules=rules,
        skills=skills,
        prompts=prompts,
        resources=resources,
        custom=custom,
        cost_baselines=run.cost_baselines,
        breaker=breaker,
        adapt=adaptation,
        adaptation=adapted,
        run_record=run.run_record.enabled,
    )


async def _fail(run: StoredRun, sink: EventSink, last_seq: int, error: str) -> None:
    """End the run as failed before (re)starting its graph: a fresh run gets `run_started`
    first, a resumed one just `run_failed` after its last event."""
    if last_seq == 0:
        await record_unstarted_run(
            run.spec, run.input, run_id=run.id, sink=sink, status="failed", reason=error
        )
    else:
        await RunEventLog(run.id, sink, next_seq=last_seq + 1).emit(
            RUN_FAILED, payload={"error": error}
        )


async def _next_job(
    worker: Worker, redis: Redis
) -> (
    StoredRun
    | UnloadableRun
    | StoredDraft
    | StoredQuestion
    | StoredDefinitionDraft
    | StoredEvaluation
    | None
):
    """An abandoned run to resume if there is one, else the next job from the run queue or the
    Architect's draft queue (waiting up to `queue_poll_s` on both); `None` if there is none. A
    run may be one this worker cannot load. An abandoned draft is queued again by the sweep, not
    here: it starts over, and only once."""
    settings = worker.settings
    run = await reclaim_expired_run(worker.sessions, settings.worker_id, settings.lease_ttl_s)
    if run is not None:
        log.info("run %s reclaimed (attempt %d)", run.id, run.attempt)
        return run
    job = await dequeue_job(redis, settings.queue_poll_s)
    if job is None:
        return None
    kind, job_id = job
    if kind == "evaluation":
        evaluation = await claim_evaluation(
            worker.sessions, job_id, settings.worker_id, settings.lease_ttl_s
        )
        if evaluation is None:
            log.warning("evaluation %s is not queued and free to claim; skipped", job_id)
        return evaluation
    if kind == "definition":
        definition = await claim_definition_draft(
            worker.sessions, job_id, settings.worker_id, settings.lease_ttl_s
        )
        if definition is None:
            log.warning("definition draft %s is not queued and free to claim; skipped", job_id)
        return definition
    if kind == "question":
        question = await claim_question(
            worker.sessions, job_id, settings.worker_id, settings.lease_ttl_s
        )
        if question is None:
            log.warning("question %s is not a queued question free to claim; skipped", job_id)
        return question
    if kind == "draft":
        draft = await claim_draft(worker.sessions, job_id, settings.worker_id, settings.lease_ttl_s)
        if draft is None:
            log.warning("draft %s is not a queued draft free to claim; skipped", job_id)
        return draft
    run = await claim_run(worker.sessions, job_id, settings.worker_id, settings.lease_ttl_s)
    if run is None:
        log.warning("run %s is not a queued run free to claim; skipped", job_id)
    return run


async def run(
    settings: WorkerSettings,
    stop: asyncio.Event,
    ready: asyncio.Event | None = None,
    *,
    runtime: AgentRuntime | None = None,
    make_runtime: RuntimeFactory | None = None,
    make_client: ClaudeClientFactory | None = None,
    sandboxes: SandboxManager | None = None,
    checkpointer: Checkpointer | None = None,
    github: GithubPublisher | None = None,
    github_remote: Callable[[str], str] | None = None,
    jira: JiraPlatform | None = None,
    github_user: GithubUserAuth | None = None,
) -> None:
    """Run abandoned and queued runs until `stop` is set; a run still going then is released
    unfinished, for another worker to resume.

    Tests pass `runtime` (used for every run, whatever its tools) or `make_runtime`, or
    `make_client` for the Claude runtime, and `sandboxes`, `checkpointer` and `github` (with
    `github_remote`, where branches are pushed); otherwise they are built from `settings`."""
    keys = build_keys(settings)
    app = build_github(settings) if github is None else None
    atlassian = build_jira(settings) if jira is None else jira
    user_auth = build_github_user(settings) if github_user is None else github_user
    redis = Redis.from_url(settings.redis_url)  # pyright: ignore[reportUnknownMemberType]
    db = create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(db, expire_on_commit=False)
    try:
        if runtime is not None:
            fixed = runtime
            open_runtime = fixed_runtimes(lambda _tools: fixed)
        elif make_runtime is not None:
            open_runtime = fixed_runtimes(make_runtime)
        else:
            open_runtime = run_runtimes(
                settings, sessions, keys, make_client or anthropic_client, user_auth
            )
        async with contextlib.AsyncExitStack() as stack:
            if sandboxes is None:
                keep = (
                    await leased_run_ids(sessions)
                    | await waiting_run_ids(sessions)
                    | await kept_sandbox_run_ids(sessions)
                )
                sandboxes = build_sandboxes(settings, keep={str(i) for i in keep})
            if checkpointer is None:
                checkpointer = await stack.enter_async_context(
                    open_checkpointer(settings.database_url)
                )
            if app is not None:
                stack.callback(app.close)
            if atlassian is not None and jira is None:
                stack.push_async_callback(atlassian.aclose)
            if user_auth is not None and github_user is None:
                stack.push_async_callback(user_auth.aclose)
            fixtures = settings.sandbox_local_root if settings.github == "fake" else None
            worker = Worker(
                settings,
                sessions,
                open_runtime,
                sandboxes,
                checkpointer,
                github=github or app,
                github_remote=github_remote
                or (fake_github_remote(fixtures) if fixtures is not None else None),
                clone_source=fake_clone_source(fixtures) if fixtures is not None else None,
                jira=atlassian,
                keys=keys,
            )
            await redis.ping()  # pyright: ignore[reportUnknownMemberType]
            log.info("worker ready")
            if settings.ready_file is not None:
                settings.ready_file.touch()
            if ready is not None:
                ready.set()
            sweep = asyncio.create_task(_sweep_gates(worker, redis))
            stack.push_async_callback(_stop_task, sweep)
            requeue = asyncio.create_task(_sweep_queue(worker, redis))
            stack.push_async_callback(_stop_task, requeue)
            kept = asyncio.create_task(_sweep_sandboxes(worker))
            stack.push_async_callback(_stop_task, kept)
            webhooks = asyncio.create_task(_sweep_jira_webhooks(worker))
            stack.push_async_callback(_stop_task, webhooks)
            answers = asyncio.create_task(_sweep_answers(worker, redis))
            stack.push_async_callback(_stop_task, answers)
            evaluations = asyncio.create_task(_sweep_evaluations(worker, redis))
            stack.push_async_callback(_stop_task, evaluations)
            while not stop.is_set():
                job = await _next_job(worker, redis)
                if isinstance(job, UnloadableRun):
                    await fail_unloadable(worker, job)
                elif isinstance(job, StoredDraft):
                    # Imported here: it builds on `architect`, which builds on this module.
                    from agentic_worker.architect_jobs import process_draft

                    await _until_stopped(process_draft(worker, job, stop, redis), stop)
                elif isinstance(job, StoredQuestion):
                    from agentic_worker.question_jobs import process_question

                    await _until_stopped(process_question(worker, job, stop), stop)
                elif isinstance(job, StoredEvaluation):
                    from agentic_worker.evaluation_jobs import process_evaluation

                    await _until_stopped(process_evaluation(worker, job, redis), stop)
                elif isinstance(job, StoredDefinitionDraft):
                    from agentic_worker.definition_jobs import process_definition

                    await _until_stopped(process_definition(worker, job, stop), stop)
                elif job is not None:
                    await _until_stopped(process_run(worker, job, stop), stop)
            log.info("worker stopping")
    finally:
        if settings.ready_file is not None:
            settings.ready_file.unlink(missing_ok=True)
        await redis.aclose()
        await db.dispose()


async def _stop_task(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _until_stopped(work: Coroutine[Any, Any, None], stop: asyncio.Event) -> None:
    """Await `work`, cancelling it if `stop` is set first (its run is released, not ended)."""
    task = asyncio.create_task(work)
    stopped = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait({task, stopped}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopped.cancel()
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def on_signal(_signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows event loops
            signal.signal(sig, on_signal)
    await run(WorkerSettings(), stop)


def main() -> None:
    configure_logging()
    install_redaction()
    # psycopg (the checkpointer's driver) cannot use Windows' default Proactor loop.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(_main(), loop_factory=loop_factory)


def _connection_secrets(
    worker: Worker, run: StoredRun
) -> Callable[[str], Awaitable[SecretStr | None]]:
    """Reads a connection's secret when a call needs it, never kept."""

    async def secret(connection_id: str) -> SecretStr | None:
        if worker.keys is None:
            return None
        try:
            return await connection_secret(
                worker.sessions, worker.keys, run.workspace_id, connection_id
            )
        except (ConnectionNotFoundError, SecretDecryptError):
            return None

    return secret


def _custom_tools(
    worker: Worker, run: StoredRun, pins: PinnedCustomTools, sessions: McpSessions
) -> CustomToolExecutor:
    """The executor of the run's user tools (15.4): the pinned versions, called through the
    guarded client."""
    return CustomToolExecutor(
        pins,
        str(run.id),
        _connection_secrets(worker, run),
        GuardPolicy.from_env(),
        on_request=pins.requested,
        sessions=sessions,
    )


async def _resource_tools(
    worker: Worker, run: StoredRun, pins: PinnedResources, sessions: McpSessions
) -> McpResourceTools:
    """`resources.read` over the run's grants (15.9). Every MCP connection's endpoint is at hand,
    since a revision of the spec may grant one the run did not start with; a call reads only what
    its node is granted, and a secret is read only for that call."""
    async with worker.sessions() as session:
        kinds = await connection_kinds(session, run.workspace_id)
    mcp = [connection for connection, kind in kinds.items() if kind == "mcp"]
    endpoints = await connection_endpoints(worker.sessions, run.workspace_id, mcp)
    return McpResourceTools(pins, endpoints, _connection_secrets(worker, run), sessions)


if __name__ == "__main__":
    main()
