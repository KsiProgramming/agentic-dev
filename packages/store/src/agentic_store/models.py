"""SQLAlchemy models. Alembic (in the api package) migrates `metadata`."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


metadata = Base.metadata

# The workspace every run belongs to until users and workspace membership exist.
DEFAULT_WORKSPACE_ID = UUID("00000000-0000-0000-0000-000000000001")

EVALUATION_TRIGGER = "evaluation"
"""The `trigger` of a run an evaluation made (17.3). Such a run is left out of everything a person
or the Architect counts: lists, the Inbox, statistics, promotion evidence and cost baselines."""

# A GitHub connection is an App installation and has no secret; a Jira connection (7.1) is an
# OAuth grant, a secret with no hint (its tokens rotate); every other provider has a secret and
# its hint.
CONNECTION_COLUMNS_CHECK = (
    "(provider = 'github' AND external_id IS NOT NULL) OR "
    "(provider = 'jira' AND secret_nonce IS NOT NULL AND secret_ciphertext IS NOT NULL) OR "
    "(provider NOT IN ('github', 'jira') AND secret_nonce IS NOT NULL "
    "AND secret_ciphertext IS NOT NULL AND key_hint IS NOT NULL)"
)


class Workspace(Base):
    """A tenant: it owns runs and connections.

    `wrapped_dek` is the workspace's data key, wrapped by the master key `key_id`. It is made when
    the first secret is stored, so a workspace with no secrets has none."""

    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    wrapped_dek: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_id: Mapped[str | None] = mapped_column(String(128))
    # The provider a run uses when nothing narrower names one (8.3); null is Claude.
    default_provider: Mapped[str | None] = mapped_column(String(16))
    # The model a Copilot agent with none of its own runs on; null is the worker's `auto`.
    copilot_model: Mapped[str | None] = mapped_column(String(128))
    # USD one Copilot AI credit is priced at, for the cost of Copilot usage; null is $0.01.
    copilot_credit_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    # The run record setting (14.5): `{enabled, include_prompts}`; null is off.
    run_record: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The rules the workspace's team wrote for its agents (15.1), plain text; null is unset.
    agent_rules: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Connection(Base):
    """A workspace's credentials for one provider, encrypted under the workspace's data key.

    `key_hint` (the last 4 characters) is the only part of the secret ever shown. A `github`
    connection holds no secret: `external_id` is its App installation and `account_login` the
    user or organisation it is installed on, `account_type` which of the two."""

    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "provider", name="uq_connections_workspace_id_provider"),
        CheckConstraint(CONNECTION_COLUMNS_CHECK, name="ck_connections_provider_columns"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    provider: Mapped[str] = mapped_column(String(32))
    secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_hint: Mapped[str | None] = mapped_column(String(8))
    external_id: Mapped[int | None] = mapped_column(BigInteger)
    account_login: Mapped[str | None] = mapped_column(String(255))
    # `User` or `Organization` for GitHub; unset for connections made before it was recorded.
    account_type: Mapped[str | None] = mapped_column(String(32))
    # Jira (7.1): the scopes the grant holds, and why the connection cannot be used (a fixed
    # reason: `invalid_grant`, `scopes`) until its account connects again.
    scopes: Mapped[list[str] | None] = mapped_column(JSONB)
    needs_attention: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GithubUserConnection(Base):
    """One person's own GitHub account, connected so a run they start can use their Copilot
    subscription (8.2). Unlike a workspace's `connections` (one row per provider), a workspace
    has one of these per person, so they live in their own table.

    `secret_*` is the encrypted grant (access token, and refresh token and expiry when the token
    kind has them), under the workspace's data key; it is never listed. `github_user_id` is
    GitHub's stable id, so connecting again as the same person replaces the row; `login` is what
    is shown. `needs_attention` is a fixed reason (`invalid_grant`, `unauthorized`) why it cannot
    be used until that person connects again."""

    __tablename__ = "github_user_connections"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "github_user_id", name="uq_github_user_connections_workspace_user"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    github_user_id: Mapped[int] = mapped_column(BigInteger)
    login: Mapped[str] = mapped_column(String(255))
    secret_nonce: Mapped[bytes] = mapped_column(LargeBinary)
    secret_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    scopes: Mapped[list[str] | None] = mapped_column(JSONB)
    needs_attention: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JiraSite(Base):
    """A Jira Cloud site a workspace's Jira connection reaches (7.1). `enabled` is the
    workspace's choice; nothing on a site is usable until projects are picked (`JiraProject`)."""

    __tablename__ = "jira_sites"
    __table_args__ = (
        UniqueConstraint("connection_id", "cloud_id", name="uq_jira_sites_connection_id_cloud_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"))
    cloud_id: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(512))
    name: Mapped[str] = mapped_column(String(255))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())


class JiraProject(Base):
    """A project of a site the workspace may use (7.1): the platform's own allowlist, since
    Atlassian's consent is per site. `key` and `name` are as they were when picked."""

    __tablename__ = "jira_projects"
    __table_args__ = (
        UniqueConstraint("site_id", "project_id", name="uq_jira_projects_site_id_project_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    site_id: Mapped[UUID] = mapped_column(ForeignKey("jira_sites.id", ondelete="CASCADE"))
    project_id: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(255))


class JiraFieldMapping(Base):
    """Which of a picked project's Jira fields holds a role (7.4): `acceptance_criteria` or
    `story_points`. Kept with its picked project, and removed with it (unpicked, its site no
    longer reached, or the connection removed). `field_name` is as it was when mapped."""

    __tablename__ = "jira_field_mappings"
    __table_args__ = (
        UniqueConstraint("project_id", "role", name="uq_jira_field_mappings_project_id_role"),
        CheckConstraint(
            "role IN ('acceptance_criteria', 'story_points')", name="ck_jira_field_mappings_role"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("jira_projects.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(32))
    field_id: Mapped[str] = mapped_column(String(255))
    field_name: Mapped[str] = mapped_column(String(255))


class JiraTrigger(Base):
    """A rule that starts a run when an issue of a picked project moves to a status (`on =
    'status'`) or gets a label (`on = 'label'`) (7.3). What runs is a template or a stored
    workflow (its latest version when `workflow_version` is null), on `repo_url` at `ref`; its
    input is the issue key."""

    __tablename__ = "jira_triggers"
    __table_args__ = (
        CheckConstraint("\"on\" IN ('status', 'label')", name="ck_jira_triggers_on"),
        CheckConstraint(
            "(template_id IS NULL) <> (workflow_id IS NULL)", name="ck_jira_triggers_target"
        ),
        Index("ix_jira_triggers_workspace_site_project", "workspace_id", "cloud_id", "project_key"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    cloud_id: Mapped[str] = mapped_column(String(64))
    project_key: Mapped[str] = mapped_column(String(32))
    on: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(255))
    template_id: Mapped[str | None] = mapped_column(String(128))
    workflow_id: Mapped[str | None] = mapped_column(String(64))
    workflow_version: Mapped[int | None] = mapped_column(Integer)
    repo_url: Mapped[str | None] = mapped_column(Text)
    ref: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JiraWebhook(Base):
    """The webhook a workspace holds on a Jira site for its triggers (7.3): Jira's id for it,
    the URL and projects it was registered with, when it expires, and the last failure to
    register or renew it (`error`, a fixed kind), cleared by the next success."""

    __tablename__ = "jira_webhooks"
    __table_args__ = (
        UniqueConstraint("workspace_id", "cloud_id", name="uq_jira_webhooks_workspace_id_cloud_id"),
        Index("ix_jira_webhooks_cloud_id_webhook_id", "cloud_id", "webhook_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    cloud_id: Mapped[str] = mapped_column(String(64))
    webhook_id: Mapped[int | None] = mapped_column(BigInteger)
    url: Mapped[str | None] = mapped_column(Text)
    projects: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    renewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(64))
    error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JiraDelivery(Base):
    """One webhook delivery a workspace received (7.3), kept 30 days. `(workspace_id, cloud_id,
    delivery_id)` is unique, so a retry of the same delivery is dropped. `outcome` is what the
    delivery came to before rules were tried (`project_not_allowed`, `own_change`, `no_match`)
    or `matched`; what each matching rule did is a `JiraTriggerFire`."""

    __tablename__ = "jira_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "cloud_id", "delivery_id", name="uq_jira_deliveries_delivery"
        ),
        Index("ix_jira_deliveries_received_at", "received_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    cloud_id: Mapped[str] = mapped_column(String(64))
    delivery_id: Mapped[str] = mapped_column(String(64))
    issue_key: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32), server_default="received")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class GithubDelivery(Base):
    """One GitHub webhook delivery the API received (7.6), by its `X-GitHub-Delivery`, kept 30
    days, so a redelivery is dropped. `outcome` is what came of it: `ignored` (not a command),
    `started`, or why a command started nothing (`not_allowed`, `no_run`, ...)."""

    __tablename__ = "github_deliveries"
    __table_args__ = (Index("ix_github_deliveries_received_at", "received_at"),)

    delivery_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32), server_default="received")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class JiraTriggerFire(Base):
    """What a rule did with a delivery that matched it (7.3): `started` (with the run),
    `already_running` (with the run still going) or `start_failed` (with the reason)."""

    __tablename__ = "jira_trigger_fires"
    __table_args__ = (Index("ix_jira_trigger_fires_trigger_at", "trigger_id", text("at DESC")),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trigger_id: Mapped[UUID] = mapped_column(ForeignKey("jira_triggers.id", ondelete="CASCADE"))
    delivery_id: Mapped[int | None] = mapped_column(
        ForeignKey("jira_deliveries.id", ondelete="SET NULL")
    )
    issue_key: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JiraOwnMove(Base):
    """A status move a run's own `jira.transition` made (7.3), so the delivery it causes does
    not start another run. Matched for 10 minutes by site, issue and status."""

    __tablename__ = "jira_own_moves"
    __table_args__ = (Index("ix_jira_own_moves_issue", "cloud_id", "issue_key", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    cloud_id: Mapped[str] = mapped_column(String(64))
    issue_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(255))
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspaceModelPrice(Base):
    """A workspace's price for a model, overriding its list price. USD per million tokens."""

    __tablename__ = "workspace_model_prices"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    model: Mapped[str] = mapped_column(String(128), primary_key=True)
    input: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    output: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    cache_write_5m: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    cache_write_1h: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    cache_read: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspacePolicy(Base):
    """A workspace's own run limits, each lower than the platform's; `NULL` keeps the platform's
    (`agentic_engine.policy.PLATFORM_POLICY`). `budget_usd` is the default budget of its runs;
    `NULL` is no budget."""

    __tablename__ = "workspace_policies"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    agents_alive: Mapped[int | None] = mapped_column(Integer)
    agents_spawned: Mapped[int | None] = mapped_column(Integer)
    max_depth: Mapped[int | None] = mapped_column(Integer)
    loop_iterations: Mapped[int | None] = mapped_column(Integer)
    wall_time_s: Mapped[int | None] = mapped_column(Integer)
    approval_ttl_s: Mapped[int | None] = mapped_column(Integer)
    budget_usd: Mapped[Decimal | None] = mapped_column(Numeric(16, 8))
    sandbox_ttl_s: Mapped[int | None] = mapped_column(Integer)
    branch_retention_days: Mapped[int | None] = mapped_column(Integer)
    review_rounds: Mapped[int | None] = mapped_column(Integer)
    feature_passes: Mapped[int | None] = mapped_column(Integer)
    # The workspace's circuit-breaker thresholds (13.7), by name; `NULL` keeps the platform's.
    breakers: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # Whether the Architect may start runs on its own (9.7, Autonomous mode); off by default.
    allow_autonomous: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Whether runs may be adapted at checkpoints (9.8) and how often per run; off / `NULL` (2).
    adapt_runs: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    max_adaptations: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Run(Base):
    """A run's mutable summary and what it was started with. Its history lives in `run_events`.

    `status` is `queued` until a worker emits `run_started`, then `running`, then the status of
    the final run event (`completed`, `failed` or `cancelled`). A run paused at a gate is
    `waiting` (no worker holds it); a decision sets it back to `queued`, and `run_resumed` to
    `running`.

    The worker running a run holds its lease (`worker_id`, `lease_expires_at`) and renews it
    while alive. A `queued` or `running` run whose lease has expired was abandoned: another worker
    may claim it and resume it from its checkpoint. `attempt` counts claims (0 = never claimed).

    The summary columns (`started_at`, `finished_at`, `pr_url`, `failure_reason`, `waiting_gate`,
    the time columns) are a projection of the run's events, written by `PostgresEventSink` with
    each event, so listing runs never scans the log. `template_id` and `repo_url` are set at
    creation, and `rerun_of` links a rerun to the run it repeats. `cancel_requested_at` is set
    when a user asks to cancel the run, or when its gate expires (`agentic_store.expiry`), with
    `cancel_reason`; the worker then ends it `cancelled`. `policy` holds the
    limits the run got when it was created (`agentic_engine.policy.Policy`); they never change,
    resumes included."""

    __tablename__ = "runs"
    __table_args__ = (
        Index(
            "ix_runs_lease_expires_at",
            "lease_expires_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        # The queue sweep (`agentic_store.queue.requeue_stale_runs`).
        Index(
            "ix_runs_queued_unleased",
            "queued_at",
            postgresql_where=text("status = 'queued' AND lease_expires_at IS NULL"),
        ),
        # The expiry sweep (`agentic_store.expiry`).
        Index(
            "ix_runs_gate_expires_at",
            "gate_expires_at",
            postgresql_where=text("status = 'waiting'"),
        ),
        # The kept-sandbox sweep (`agentic_store.sandboxes`).
        Index(
            "ix_runs_sandbox_kept_until",
            "sandbox_kept_until",
            postgresql_where=text("sandbox_removed_at IS NULL"),
        ),
        # Listing runs, newest first.
        Index(
            "ix_runs_workspace_created", "workspace_id", text("created_at DESC"), text("id DESC")
        ),
        # The runs on a pull request (7.6, `agentic_store.pr_review`).
        Index("ix_runs_pr_url", "pr_url", postgresql_where=text("pr_url IS NOT NULL")),
        Index(
            "ix_runs_pr_review_url",
            text("(pr_review ->> 'pr_url')"),
            postgresql_where=text("pr_review IS NOT NULL"),
        ),
        # A trigger's active run on an issue (`agentic_store.jira_triggers`).
        Index(
            "ix_runs_jira_trigger_active",
            "jira_trigger_id",
            postgresql_where=text(
                "jira_trigger_id IS NOT NULL AND status IN ('queued', 'running', 'waiting')"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    status: Mapped[str] = mapped_column(String(32))
    spec: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    policy: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    # The run record (14.5): the setting frozen at creation (`enabled`, `include_prompts`) and the
    # outcome the event sink adds (`status`, `reason`, `url`, `commit`); null on older runs.
    run_record: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    input: Mapped[str] = mapped_column(Text, server_default="")
    # The `RepoSource` the run works on, if any.
    repo: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, server_default="0")
    # The template the spec was built from, if any (e.g. `generate-docs`).
    template_id: Mapped[str | None] = mapped_column(String(128))
    # The template's options the run was started with (for "Edit and rerun" later). A run of a
    # published workspace template (15.2, `template_id` null) keeps `{template_version, values}`:
    # the values as `[{key, title, value}]`, the spec being the bound one in `spec`.
    template_parameters: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The stored workflow version the spec was read from, if any (5.7).
    workflow_id: Mapped[str | None] = mapped_column(String(64))
    workflow_version: Mapped[int | None] = mapped_column(Integer)
    # A copy of each stored workflow version the spec calls (6.5), by `<id>@<version>`.
    subflows: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    repo_url: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pr_url: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # `{node_id, title, expires_at}` of the gate the run is paused at.
    waiting_gate: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # When that gate expires: the worker then cancels the run (`agentic_store.expiry`).
    gate_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rerun_of: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    # A rerun from a step (12.4): `{node_id, use_wip, edited}`, the top-level step of `rerun_of`
    # it starts from, whether that step's uncommitted work is restored, and the parameter paths
    # changed (never their values). Null for a run that starts from the beginning.
    rerun_from: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # What started the run: `manual` (a person, from the web), `api`, `rerun`, `jira` (7.3) or
    # `github` (7.6, a review comment on its pull request) or `architect` (9.7).
    trigger: Mapped[str] = mapped_column(String(32), server_default="api")
    # The golden case an `evaluation` run runs (17.3): `{evaluation_id, workflow_id, version,
    # case}`. Null for every other run.
    evaluation: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The Architect draft that started the run (9.7, `trigger` `architect`).
    architect_draft_id: Mapped[UUID | None] = mapped_column(ForeignKey("architect_drafts.id"))
    # A run a Jira trigger started (7.3): the rule, and the issue `{cloud_id, site, key, url}`;
    # a rerun keeps the issue.
    jira_trigger_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jira_triggers.id", ondelete="SET NULL")
    )
    jira_issue: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The issue as every agent of the run is told it (7.4, `agentic_engine.IssueBrief`): read
    # from Jira once, on the run's first attempt, and reused by its resumes and by a rerun from a
    # step. Null until read, and for a run with no `jira_issue`.
    jira_brief: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # A follow-up of a pull request review (7.6): `{pr_url, full_name, number, head_branch,
    # after_sha, after_at, kind, comment_id, comment_url, author, delivery_id}`, references only,
    # and the review its agents are told (`agentic_engine.ReviewBrief`), read once before its
    # first step. Null for every other run.
    pr_review: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    pr_review_brief: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The Markdown spec file a run was given as its input (7.7): `{source, name, path,
    # ref, size, sha256, text}`, uploaded or read from the repo when the run was created;
    # its agents are told it and it is the run artifact `spec-input.md`. A rerun keeps it.
    spec_file: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The rule files every agent of the run is told (15.1, `agentic_runtime.rules.RuleFiles`): the
    # workspace's rules and the repo's root and folder files at the base commit, read once before
    # the first step. Null until read; reused by resumes and by a rerun from a step.
    rule_files: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The skill versions each agent node is pinned to (15.3), `{node_id: [{id, version}]}`, frozen
    # when the run was created: a resume or a rerun tells the same ones. Null: no node has skills.
    skills: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The MCP resources each agent node is granted (15.9), `{node_id: [grant]}`, and the team
    # prompt each takes its instructions from, `{node_id: {prompt, version, arguments}}`, frozen
    # when the run was created. Null: no node has any.
    mcp_resources: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    prompts: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The user tools the run is pinned to (15.4), `{pins, versions}` as `custom_tools_column` builds
    # it, frozen when the run was created. Null: the workflow pins none.
    custom_tools: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The person's GitHub connection whose Copilot the run uses (8.2), and their login as it was
    # when the run started (it outlives the connection). Null: the run is on Claude.
    copilot_connection_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("github_user_connections.id", ondelete="SET NULL")
    )
    copilot_login: Mapped[str | None] = mapped_column(String(255))
    # The provider the run was started on, and the providers its agents use (8.3). `provider_map`
    # is the resolution frozen when the run was created (`ResolvedProviders.to_json`): each
    # agent's provider and model, so a resume never moves a half-done run. Null for a run from
    # before 8.3, which resolves again from `provider`.
    provider: Mapped[str] = mapped_column(String(16), server_default="claude")
    providers: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)), server_default=text("ARRAY['claude']::varchar[]")
    )
    provider_map: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The branch the run works on: its repo's `ref`, else the default branch of a repo it created.
    branch: Mapped[str | None] = mapped_column(Text)
    # Time spent executing and paused at gates, in closed stretches (`sink.summary_values`):
    # `active_ms` is null until the run starts. The open stretch, if any, began at
    # `active_since` or `waiting_since`.
    active_ms: Mapped[int | None] = mapped_column(BigInteger)
    waiting_ms: Mapped[int] = mapped_column(BigInteger, server_default="0")
    active_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    waiting_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When a user asked to cancel the run (`agentic_store.cancel`), or its gate expired, and why:
    # the `reason` of its `run_cancelled` event, which also sets it.
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    # When the run last became `queued` (created, decided at a gate, cancelled or expired while
    # waiting), and when the queue sweep last pushed its id again (`agentic_store.queue`). A
    # sweep never moves `queued_at`, so "Queued 4 min ago" stays true.
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The commit the run's first clone was at (12.2); its later sandboxes are cloned there, so
    # its saved branches apply and its agents read the same code. Null until it has a sandbox.
    base_sha: Mapped[str | None] = mapped_column(String(40))
    # Until when the sandbox of a failed or cancelled run is kept (12.3): the end event's
    # `sandbox_kept_until`, moved to now when a user asks to remove it. A worker's sweep removes it
    # after that and sets `sandbox_removed_at`. Null for a run whose sandbox was not kept.
    sandbox_kept_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sandbox_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Totals of the run's `usage` events.
    input_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    estimated_usd: Mapped[Decimal] = mapped_column(Numeric(16, 8), server_default="0")
    # False once a usage event had no price: `estimated_usd` is then a lower bound.
    cost_complete: Mapped[bool] = mapped_column(Boolean, server_default=true())
    # How many times a writer tried to change a protected path (13.5), one per
    # `protected_path_refused` event.
    protected_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    # The run's share-edited totals (14.3, `EditCounts` without files) over its approved gates;
    # NULL until a counted approval, never zero.
    edit_counts: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # How many times a circuit breaker paused the run (13.7), one per `breaker_tripped` event.
    breaker_trips: Mapped[int] = mapped_column(Integer, server_default="0")
    # What each node usually costs (node id -> `{mean_usd, runs}`), worked out when the run was
    # created from the last completed runs of its workflow, so a resume never moves it (13.7).
    cost_baselines: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # Runtime adaptation (9.8): the revision of the run's spec it is on (1 is `spec`, the one it
    # was created with; later ones are in `run_spec_revisions`), a copy of the latest revision's
    # spec so reading a run costs no query (`current_spec`, null until the first revision), how
    # many adaptations it has taken, and the mean tasks per plan of each orchestrator in the last
    # completed runs of its workflow, frozen when it was created (`{node_id: {mean_tasks, runs}}`).
    spec_revision: Mapped[int] = mapped_column(Integer, server_default="1")
    current_spec: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    adaptations: Mapped[int] = mapped_column(Integer, server_default="0")
    plan_baselines: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunSpecRevision(Base):
    """One revision of a run's spec (9.8), append only (a trigger refuses an update or a delete):
    `revision` counts from 2, since 1 is `runs.spec`. `ops` are the graph operations applied to
    `base_revision`'s spec, `adaptation_id` is the Architect draft that proposed them and `source`
    who applied them: `auto` (a parameter tweak), `autonomous` or `person`."""

    __tablename__ = "run_spec_revisions"
    __table_args__ = (
        UniqueConstraint("run_id", "revision", name="uq_run_spec_revisions_run_id_revision"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"))
    revision: Mapped[int] = mapped_column(Integer)
    base_revision: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    ops: Mapped[list[JsonValue]] = mapped_column(JSONB)
    adaptation_id: Mapped[UUID | None] = mapped_column(ForeignKey("architect_drafts.id"))
    source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RepoProfileRow(Base):
    """A repository at one commit, as facts and a short summary (9.1), built once and reused by
    every run at that commit. The key is per workspace, so a private repo's profile never leaves
    the workspace that can read it, and per `profiler_version`, so changed detection builds it
    again. `facts` is a `RepoProfile`; `summary` is a model's plain text about it, made by
    `summary_provider`'s `summary_model`, or null with `summary_error` (a fixed code) when the
    call failed: the next run at the same commit tries it again."""

    __tablename__ = "repo_profiles"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "repo",
            "sha",
            "profiler_version",
            name="uq_repo_profiles_workspace_repo_sha_version",
        ),
        Index("ix_repo_profiles_workspace_repo_created", "workspace_id", "repo", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    repo: Mapped[str] = mapped_column(String(255))
    sha: Mapped[str] = mapped_column(String(40))
    profiler_version: Mapped[int] = mapped_column(Integer)
    facts: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    summary: Mapped[str | None] = mapped_column(Text)
    summary_provider: Mapped[str | None] = mapped_column(String(32))
    summary_model: Mapped[str | None] = mapped_column(String(128))
    summary_error: Mapped[str | None] = mapped_column(String(64))
    built_by_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ArchitectDraftRow(Base):
    """A goal the Flow Architect drafts a workflow for (9.4), a queued worker job: `queued` when
    the API stores it, `running` while a worker holds its lease, then `valid`, `invalid`,
    `no_proposal` or `failed` (`failure` is a fixed code). `result` is the worker's
    `ArchitectDraft` (ops, spec, issues, rounds, usage, final text). The base is a blank workflow
    (`base_name`) or a stored one (`base_workflow_id` at the `base_version` resolved when the
    draft was made). A draft never runs or saves a workflow by itself: accepting one records the
    workflow and version it became."""

    __tablename__ = "architect_drafts"
    __table_args__ = (
        CheckConstraint(
            "(base_name IS NULL) <> (base_workflow_id IS NULL)", name="ck_architect_drafts_base"
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'valid', 'invalid', 'no_proposal', 'answered', "
            "'failed')",
            name="ck_architect_drafts_status",
        ),
        CheckConstraint(
            "kind IN ('goal', 'message', 'adaptation')", name="ck_architect_drafts_kind"
        ),
        CheckConstraint(
            "mode IN ('manual', 'assisted', 'autonomous')", name="ck_architect_drafts_mode"
        ),
        Index("ix_architect_drafts_thread", "thread_id", "created_at"),
        Index("ix_architect_drafts_workspace_created", "workspace_id", text("created_at DESC")),
        Index(
            "ix_architect_drafts_live_lease",
            "lease_expires_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    goal: Mapped[str] = mapped_column(Text)
    repo: Mapped[str] = mapped_column(String(255))
    base_name: Mapped[str | None] = mapped_column(String(255))
    base_workflow_id: Mapped[str | None] = mapped_column(String(64))
    base_version: Mapped[int | None] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(16), server_default="assisted")
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(128))
    copilot_connection_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("github_user_connections.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    failure: Mapped[str | None] = mapped_column(String(32))
    result: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # When the sweep last pushed the id, like `runs.enqueued_at`.
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, server_default="0")
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_workflow_id: Mapped[str | None] = mapped_column(String(64))
    accepted_version: Mapped[int | None] = mapped_column(Integer)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 9.5: the conversation this turn belongs to, whether it is the first `goal` or a chat
    # `message` (its text stays in `goal`), the unsaved edits its base included, and the person's
    # decision on its proposal.
    thread_id: Mapped[UUID] = mapped_column(ForeignKey("architect_threads.id"))
    kind: Mapped[str] = mapped_column(String(16), server_default="goal")
    pending_ops: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    decision: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 9.7: the budget an Autonomous draft's run gets (the request's, else the workspace's), what
    # its hand-off decided (`{started, reason?}`) and the run it started.
    budget_usd: Mapped[Decimal | None] = mapped_column(Numeric(16, 8))
    launch: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"), unique=True)
    # 9.8: an `adaptation` draft is the Architect's proposal at a checkpoint of a run: the run it
    # adapts and the checkpoint (`{kind, node_id, details}`).
    run_id_adapted: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    checkpoint: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # 9.11: the Markdown file the draft (or the turn) was asked to work from, as a run's spec file
    # (`{source, name, path, ref, size, sha256, text}`); the latest one in a thread stays in effect.
    goal_file: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)


class ArchitectThreadRow(Base):
    """A conversation with the Architect (9.5); each turn is an `ArchitectDraftRow`. `workflow_id`
    is unset until the thread is bound to a workflow (its goal draft was accepted, or its first
    turn started from a stored workflow). The provider, model and connection are the thread's, so
    every turn runs the same way."""

    __tablename__ = "architect_threads"
    __table_args__ = (
        CheckConstraint("mode IN ('manual', 'assisted')", name="ck_architect_threads_mode"),
        Index(
            "ix_architect_threads_workflow", "workspace_id", "workflow_id", text("created_at DESC")
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    workflow_id: Mapped[str | None] = mapped_column(String(64))
    repo: Mapped[str] = mapped_column(String(255))
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(128))
    copilot_connection_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("github_user_connections.id", ondelete="SET NULL")
    )
    # 9.7: `assisted` (the turn proposes ops) or `manual` (Suggest only: no `propose_ops`).
    mode: Mapped[str] = mapped_column(String(16), server_default="assisted")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ArchitectDraftEventRow(Base):
    """One agent event of a draft, append only. `(draft_id, seq)` is unique and gives the order;
    `seq` starts at 1. A draft started again after a lost worker begins with a new `attempt`
    marker event and carries on numbering."""

    __tablename__ = "architect_draft_events"
    __table_args__ = (
        UniqueConstraint("draft_id", "seq", name="uq_architect_draft_events_draft_id_seq"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    draft_id: Mapped[UUID] = mapped_column(ForeignKey("architect_drafts.id"))
    seq: Mapped[int]
    type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunQuestionRow(Base):
    """A question a person asked a run (14.4), a queued worker job like a draft: `queued` when the
    API stores it, `running` while a worker holds its lease, then `answered` or `failed` (`failure`
    is a fixed code). One conversation per run: `position` numbers its questions from 1, and one
    question is in flight per run. `answer` is the redacted text, `citations` and `turns_read` are
    `{seq, step}` lists the platform worked out from what the tools returned, and `usage` is the
    question's cost, which belongs to the workspace: it never touches the run's. `as_of_seq` is the
    run's last event when a worker first claimed the question, so a retry reads the same record."""

    __tablename__ = "run_questions"
    __table_args__ = (
        UniqueConstraint("run_id", "position", name="uq_run_questions_run_id_position"),
        CheckConstraint(
            "status IN ('queued', 'running', 'answered', 'failed')",
            name="ck_run_questions_status",
        ),
        Index(
            "ix_run_questions_live_lease",
            "lease_expires_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_run_questions_workspace_finished", "workspace_id", "finished_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"))
    position: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(Text)
    anchor: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(128))
    copilot_connection_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("github_user_connections.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    failure: Mapped[str | None] = mapped_column(String(32))
    answer: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    turns_read: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    dropped_citations: Mapped[int] = mapped_column(Integer, server_default="0")
    usage: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    as_of_seq: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # When the sweep last pushed the id, like `runs.enqueued_at`.
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, server_default="0")
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunQuestionEventRow(Base):
    """One agent event of a question, append only (the deltas are not kept). `(question_id, seq)`
    is unique and gives the order; `seq` starts at 1."""

    __tablename__ = "run_question_events"
    __table_args__ = (
        UniqueConstraint("question_id", "seq", name="uq_run_question_events_question_id_seq"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    question_id: Mapped[UUID] = mapped_column(ForeignKey("run_questions.id"))
    seq: Mapped[int]
    type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DefinitionDraftRow(Base):
    """A definition drafted from a Markdown file (15.5), a queued worker job like a question:
    `queued`, `running` while a worker holds its lease, then `ready`, `nothing_found` or `failed`
    (`failure` is a fixed code). `file` is `{source, name, path, ref, repo, size, sha256,
    redactions, text}`: the text is the redacted one. `result` is what the platform's checks kept,
    `saved` maps a drafted item to what a person's save made of it, and `usage` is its cost."""

    __tablename__ = "definition_drafts"
    __table_args__ = (
        CheckConstraint("kind IN ('tool', 'skill', 'template')", name="ck_definition_drafts_kind"),
        CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'nothing_found', 'failed')",
            name="ck_definition_drafts_status",
        ),
        Index(
            "ix_definition_drafts_live_lease",
            "lease_expires_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_definition_drafts_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    kind: Mapped[str] = mapped_column(String(16))
    file: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(Text, server_default="")
    workflow_id: Mapped[str | None] = mapped_column(String(64))
    workflow_version: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(128))
    copilot_connection_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("github_user_connections.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    failure: Mapped[str | None] = mapped_column(String(32))
    result: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    saved: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default="{}")
    usage: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, server_default="0")
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DefinitionDraftEventRow(Base):
    """One agent event of a definition draft, append only (a trigger refuses `UPDATE` and
    `DELETE`); `(draft_id, seq)` is unique and gives the order."""

    __tablename__ = "definition_draft_events"
    __table_args__ = (
        UniqueConstraint("draft_id", "seq", name="uq_definition_draft_events_draft_id_seq"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    draft_id: Mapped[UUID] = mapped_column(ForeignKey("definition_drafts.id"))
    seq: Mapped[int]
    type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunEventRow(Base):
    """One event of a run, append only. `(run_id, seq)` is unique and gives the order."""

    __tablename__ = "run_events"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_run_events_run_id_seq"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"))
    seq: Mapped[int]
    type: Mapped[str] = mapped_column(String(64))
    node_id: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RunArtifact(Base):
    """One version of a run artifact (4.3), append only: `(run_id, name, version)` is its key, and
    versions are numbered per name from 1. The run's state names the versions it uses; the
    content is only here."""

    __tablename__ = "run_artifacts"

    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    # The writer's `output_schema`, if it had one.
    output_schema: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunBranch(Base):
    """One saved version of a run's writer or integration branch (12.2), append only:
    `(run_id, branch, version)` is its key, versions are numbered per branch from 1, and a new
    one is written only when the branch's tip moved. `data` is a git bundle of the branch's
    commits on top of `base_sha` (`agentic_sandbox.export_branch`); the latest version of each
    writer and integration branch is fetched into a fresh sandbox.

    A `wip` version (12.3) is a writer's uncommitted work when its run failed or was cancelled,
    on `wip/<run>/<key>`; it is never restored. `changes` are the files the version changed on
    top of `base_sha`, as a gate shows them (`agentic_engine.gate.FileChange`), or
    `changes_error`. Past the run's `branch_retention_days`, `data` is dropped
    (`bundle_removed_at`); the row and its `changes` stay."""

    __tablename__ = "run_branches"
    __table_args__ = (
        CheckConstraint("kind IN ('writer', 'integration', 'wip')", name="ck_run_branches_kind"),
    )

    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(255), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The writer key the branch belongs to: a node id, `<orchestrator>.<task>`, or an
    # orchestrator's id for its integration branch.
    node_key: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16))
    base_sha: Mapped[str] = mapped_column(String(40))
    head_sha: Mapped[str] = mapped_column(String(40))
    commits: Mapped[int] = mapped_column(Integer)
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes | None] = mapped_column(LargeBinary)
    changes: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    changes_error: Mapped[str | None] = mapped_column(Text)
    # The newest commits of the version with their trailers (14.1); null before 14.1.
    commit_log: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    # The top-level step the version was saved in (12.4): a rerun from a step restores the
    # versions saved before it. Null for versions saved before 12.4.
    step: Mapped[str | None] = mapped_column(String(128))
    bundle_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Workflow(Base):
    """A stored workflow (5.1), keyed by its workspace and its spec's `id`. Its versions are in
    `workflow_versions`; `latest_version` is the one a change must start from."""

    __tablename__ = "workflows"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    latest_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkflowVersion(Base):
    """One version of a workflow, append only (a trigger refuses `UPDATE` and `DELETE`): the spec,
    and the graph operations that made it from `base_version` (both unset for version 1). A
    restore (5.7) copies the spec of version `restored_from` and has no ops."""

    __tablename__ = "workflow_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="fk_workflow_versions_workflow",
        ),
        CheckConstraint("version >= 1", name="ck_workflow_versions_version"),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    spec: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    base_version: Mapped[int | None] = mapped_column(Integer)
    ops: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    restored_from: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkflowPublication(Base):
    """A published version of a workflow (6.6), append only (a trigger refuses `UPDATE` and
    `DELETE`). A workflow with one is a composite: other workflows call its published versions,
    and its other versions are drafts."""

    __tablename__ = "workflow_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id", "version"],
            [
                "workflow_versions.workspace_id",
                "workflow_versions.workflow_id",
                "workflow_versions.version",
            ],
            name="fk_workflow_publications_version",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # What the quality gate said when it was published (17.3): `{state, ...}`; null before.
    gate: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)


class Skill(Base):
    """A skill of a workspace (15.3), keyed by its id (its `SKILL.md`'s `name`). Its versions are
    in `skill_versions`; `latest_version` is the one a new import follows."""

    __tablename__ = "skills"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    skill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    latest_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SkillVersion(Base):
    """One version of a skill, append only (a trigger refuses `UPDATE` and `DELETE`): its
    description and body, its text `files` as `[{path, content, size, sha256}]` and the platform
    `tools` it needs."""

    __tablename__ = "skill_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "skill_id"],
            ["skills.workspace_id", "skills.skill_id"],
            name="fk_skill_versions_skill",
        ),
        CheckConstraint("version >= 1", name="ck_skill_versions_version"),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    files: Mapped[list[dict[str, JsonValue]]] = mapped_column(JSONB, server_default="[]")
    tools: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SkillPublication(Base):
    """A published version of a skill (15.3), append only (a trigger refuses `UPDATE` and
    `DELETE`). Once a skill has one, its other versions are drafts that cannot be attached."""

    __tablename__ = "skill_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "skill_id", "version"],
            [
                "skill_versions.workspace_id",
                "skill_versions.skill_id",
                "skill_versions.version",
            ],
            name="fk_skill_publications_version",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Prompt(Base):
    """A team prompt of a workspace (15.9), keyed by its id. Its versions are in
    `prompt_versions`; `latest_version` is the one a new version follows."""

    __tablename__ = "prompts"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    prompt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    latest_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PromptVersion(Base):
    """One version of a team prompt, append only: its text with `{{argument}}` slots, its
    `arguments` as `[{name, description, required}]` and its `source`
    `{connection, prompt, captured_at}`."""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "prompt_id"],
            ["prompts.workspace_id", "prompts.prompt_id"],
            name="fk_prompt_versions_prompt",
        ),
        CheckConstraint("version >= 1", name="ck_prompt_versions_version"),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    prompt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    arguments: Mapped[list[dict[str, JsonValue]]] = mapped_column(JSONB, server_default="[]")
    source: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PromptPublication(Base):
    """A published version of a team prompt (15.9), append only. Only published versions can be
    used."""

    __tablename__ = "prompt_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "prompt_id", "version"],
            [
                "prompt_versions.workspace_id",
                "prompt_versions.prompt_id",
                "prompt_versions.version",
            ],
            name="fk_prompt_publications_version",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    prompt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ToolConnection(Base):
    """The endpoint a team hosts for its own tools (15.4), with its credential encrypted under the
    workspace's data key (`secret_*`, bound to the workspace, row and connection id). A trigger
    refuses a change to what a version was published against (id, kind, `base_url`, auth, header);
    only the name and the secret can change. `key_hint` is the only part of the secret shown."""

    __tablename__ = "tool_connections"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "connection_id", name="uq_tool_connections_workspace_connection"
        ),
        CheckConstraint("kind IN ('http', 'mcp')", name="ck_tool_connections_kind"),
        CheckConstraint("auth IN ('none', 'bearer', 'header')", name="ck_tool_connections_auth"),
        CheckConstraint(
            "auth <> 'header' OR header_name IS NOT NULL", name="ck_tool_connections_header"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    connection_id: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(16))
    base_url: Mapped[str] = mapped_column(Text)
    auth: Mapped[str] = mapped_column(String(16))
    header_name: Mapped[str | None] = mapped_column(String(64))
    secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_hint: Mapped[str | None] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomTool(Base):
    """A user tool of a workspace (15.4), keyed by its id (nodes name it `custom.<tool_id>`)."""

    __tablename__ = "custom_tools"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    tool_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    latest_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomToolVersion(Base):
    """One version of a user tool, append only (a trigger refuses `UPDATE` and `DELETE`). The three
    legs and `writes` have no default: the author states them."""

    __tablename__ = "custom_tool_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "tool_id"],
            ["custom_tools.workspace_id", "custom_tools.tool_id"],
            name="fk_custom_tool_versions_tool",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "connection_id"],
            ["tool_connections.workspace_id", "tool_connections.connection_id"],
            name="fk_custom_tool_versions_connection",
        ),
        CheckConstraint("version >= 1", name="ck_custom_tool_versions_version"),
        CheckConstraint("NOT writes OR sends_out", name="ck_custom_tool_versions_writes_send"),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    tool_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    connection_id: Mapped[str] = mapped_column(String(48))
    path: Mapped[str | None] = mapped_column(Text)
    remote_tool: Mapped[str | None] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text)
    input_schema: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    output_schema: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    annotations: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    writes: Mapped[bool] = mapped_column(Boolean)
    reads_private: Mapped[bool] = mapped_column(Boolean)
    reads_untrusted: Mapped[bool] = mapped_column(Boolean)
    sends_out: Mapped[bool] = mapped_column(Boolean)
    timeout_s: Mapped[int] = mapped_column(Integer)
    input_schema_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomToolPublication(Base):
    """A published version of a user tool (15.4), append only. Once a tool has one, its other
    versions are drafts that cannot be pinned."""

    __tablename__ = "custom_tool_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "tool_id", "version"],
            [
                "custom_tool_versions.workspace_id",
                "custom_tool_versions.tool_id",
                "custom_tool_versions.version",
            ],
            name="fk_custom_tool_publications_version",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    tool_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Approval(Base):
    """A human decision at a gate of a run, `approve` or `reject`; the paused run continues with
    it. One per pass of a gate in a run: `iteration` is 1 for a gate that runs once, and counts
    the pauses of a gate in a loop's body (7.8). Gates in maps will need a further key."""

    __tablename__ = "approvals"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "node_id", "iteration", name="uq_approvals_run_id_node_id_iteration"
        ),
        CheckConstraint(
            "decision IN ('approve', 'reject', 'changes')", name="ck_approvals_decision"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"))
    node_id: Mapped[str] = mapped_column(String(64))
    iteration: Mapped[int] = mapped_column(Integer, server_default="1")
    decision: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(Text)
    # Who decided; unset until users and auth exist.
    decided_by: Mapped[str | None] = mapped_column(String(255))
    # An approval's edits (`FileEdit`s as JSON), which the gate commits; NULL is none.
    edits: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    # What the approval changed of the agent's lines (14.3, `EditCounts` with its files): counts
    # only. NULL for a decision that is not counted and for approvals before 14.3.
    edit_counts: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # A selection gate's approval: the keys of the items chosen (6.7); NULL for other gates.
    selection: Mapped[list[str] | None] = mapped_column(JSONB)
    # A request for changes' comments (7.8, `GateComment`s as JSON); NULL for other decisions.
    comments: Mapped[list[JsonValue] | None] = mapped_column(JSONB)
    # A review gate's approval: the fingerprints of the review comments dismissed (13.6).
    dismissed: Mapped[list[str] | None] = mapped_column(JSONB)
    # A review gate's request for changes: the fingerprints of the findings the approver
    # sent back to the writer (13.12).
    send_back: Mapped[list[str] | None] = mapped_column(JSONB)
    # The optional writes the approver approved, by write id (14.5); NULL when none.
    approved_writes: Mapped[list[str] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunLearning(Base):
    """What a run left behind when it ended (9.9), one row per ended run, written by
    `PostgresEventSink` in the transaction of its end event (`agentic_store.learning`).

    The final graph is a reference (`workflow_id`, `workflow_version`, null for a template or an
    ad hoc spec, and `spec_revision` with how many `adaptations` it took), never a copy: versions
    and revisions are append only. The edits are the Architect draft the workflow came from (its
    ops, and how many a person accepted), the ops people made on later versions up to the one
    that ran (`person_ops`, counts by kind) and the decisions at the run's gates (`gates`). The
    outcome is the end `status` (`completed`, `failed`, `cancelled` or `expired`), `pr_opened`,
    `active_ms` and `cost_usd`."""

    __tablename__ = "run_learning"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'failed', 'cancelled', 'expired')",
            name="ck_run_learning_status",
        ),
        Index("ix_run_learning_workflow", "workspace_id", "workflow_id", "workflow_version"),
    )

    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    workflow_id: Mapped[str | None] = mapped_column(String(64))
    workflow_version: Mapped[int | None] = mapped_column(Integer)
    spec_revision: Mapped[int] = mapped_column(Integer)
    adaptations: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    draft_id: Mapped[UUID | None] = mapped_column(ForeignKey("architect_drafts.id"))
    draft_ops_proposed: Mapped[int] = mapped_column(Integer, server_default="0")
    draft_ops_accepted: Mapped[int] = mapped_column(Integer, server_default="0")
    person_ops: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    gates: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    pr_opened: Mapped[bool] = mapped_column(Boolean, server_default=false())
    active_ms: Mapped[int | None] = mapped_column(BigInteger)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(16, 8), server_default="0")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunRating(Base):
    """A person's rating of an ended run (9.9): `up` or `down`, with an optional plain-text note.
    One per run, changed or removed by the person. Never users' ratings: there are no users yet,
    so it is the workspace's."""

    __tablename__ = "run_ratings"
    __table_args__ = (
        CheckConstraint("value IN ('up', 'down')", name="ck_run_ratings_value"),
        CheckConstraint("char_length(note) <= 500", name="ck_run_ratings_note"),
    )

    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    value: Mapped[str] = mapped_column(String(4))
    note: Mapped[str | None] = mapped_column(Text)
    rated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspaceTemplate(Base):
    """A stored workflow version offered as a template of its workspace (9.9). It refers to the
    version and keeps no spec copy (principle 1). A workflow has at most one live row (no
    `withdrawn_at`); a withdrawn row stays as the history, and `evidence` is what the record said
    when the row was last refreshed. 15.2 adds a person's published template to the same row."""

    __tablename__ = "workspace_templates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id", "version"],
            [
                "workflow_versions.workspace_id",
                "workflow_versions.workflow_id",
                "workflow_versions.version",
            ],
            name="fk_workspace_templates_version",
        ),
        # One live template per workflow.
        Index(
            "uq_workspace_templates_live",
            "workspace_id",
            "workflow_id",
            unique=True,
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
        CheckConstraint(
            "origin IN ('promoted', 'published')", name="ck_workspace_templates_origin"
        ),
        Index(
            "uq_workspace_templates_template_version",
            "workspace_id",
            "workflow_id",
            "template_version",
            unique=True,
            postgresql_where=text("template_version IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    workflow_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    promoted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    # 15.2: `promoted` rows are 9.9's (the rule found them); `published` rows are a person's
    # template, with its own name, description, icon and parameters (bound to the version's spec by
    # path, `agentic_engine.templates.parameters`) and a `template_version` (1, 2, ... a workflow).
    # A promoted row has no name, icon or template version: the spec's own name is shown.
    origin: Mapped[str] = mapped_column(String(16), server_default="promoted")
    name: Mapped[str | None] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(500))
    icon: Mapped[str | None] = mapped_column(String(32))
    parameters: Mapped[list[JsonValue]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    template_version: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Why a withdrawn row left the gallery: `replaced` (a newer publish), `unpublished`, or the
    # promotion rule's reason (`hidden`, `too_few_runs`, ...). Null while live, and on rows from
    # before 15.2.
    withdrawn_reason: Mapped[str | None] = mapped_column(String(32))
    # What the quality gate said when this version was offered (17.3); null before.
    gate: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)


class WorkspaceTemplateHidden(Base):
    """A workflow version a person hid from the gallery and the Architect (9.9): it is never
    offered again, while a newer version that passes is."""

    __tablename__ = "workspace_template_hidden"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id", "version"],
            [
                "workflow_versions.workspace_id",
                "workflow_versions.workflow_id",
                "workflow_versions.version",
            ],
            name="fk_workspace_template_hidden_version",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    hidden_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base):
    """One action in a workspace, append only (a trigger refuses `UPDATE` and `DELETE`). It is
    written in the transaction of the change it records (`agentic_store.audit`), so it exists if
    and only if the change was committed. `actor_type` is `user` or `system` (the worker);
    `actor_id` is unset until users and auth exist. `run_id` has no foreign key, so an entry
    outlives what it names."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("actor_type IN ('user', 'system')", name="ck_audit_events_actor_type"),
        # Listing a workspace's activity, newest first.
        Index("ix_audit_events_workspace_at", "workspace_id", text("at DESC"), text("id DESC")),
        Index("ix_audit_events_run_id", "run_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    action: Mapped[str] = mapped_column(String(64))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(String(255))
    run_id: Mapped[UUID | None]
    node_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default="{}")


class WorkflowCaseRow(Base):
    """A golden case of a stored workflow (17.3): `definition` is a `WorkflowCase` as given."""

    __tablename__ = "workflow_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="fk_workflow_cases_workflow",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    definition: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    hash: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkflowRubricRow(Base):
    """The rubric a workflow's cases are judged against (17.3), one per workflow."""

    __tablename__ = "workflow_rubrics"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="fk_workflow_rubrics_workflow",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rubric: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    hash: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkflowEvaluationRow(Base):
    """An evaluation of one version on its workflow's cases (17.3), a queued worker job that takes
    one step at a time: `queued`, `running` while a worker holds its lease, `waiting` while
    `current`'s case run goes, then `completed`, `failed` or `cancelled`. `cases` and `rubric` are
    frozen when it starts; `before` holds the previous version's result of each case."""

    __tablename__ = "workflow_evaluations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="fk_workflow_evaluations_workflow",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'waiting', 'completed', 'failed', 'cancelled')",
            name="ck_workflow_evaluations_status",
        ),
        CheckConstraint(
            "target IN ('composite', 'template')", name="ck_workflow_evaluations_target"
        ),
        Index(
            "ix_workflow_evaluations_workflow",
            "workspace_id",
            "workflow_id",
            "version",
            "created_at",
        ),
        Index(
            "uq_workflow_evaluations_live",
            "workspace_id",
            "workflow_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'waiting')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column()
    workflow_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    previous_version: Mapped[int | None] = mapped_column(Integer)
    target: Mapped[str] = mapped_column(String(16))
    cases: Mapped[list[JsonValue]] = mapped_column(JSONB)
    rubric: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(String(16))
    copilot_connection_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("github_user_connections.id", ondelete="SET NULL")
    )
    copilot_login: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    failure: Mapped[str | None] = mapped_column(String(32))
    before: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default="{}")
    current: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, server_default="0")
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationResultRow(Base):
    """One run of one case on one version (17.3), append only. `result` is a `GoldenResult`."""

    __tablename__ = "evaluation_results"
    __table_args__ = (
        UniqueConstraint(
            "evaluation_id", "side", "case_id", "attempt", name="uq_evaluation_results_attempt"
        ),
        Index(
            "ix_evaluation_results_version",
            "workspace_id",
            "workflow_id",
            "version",
            "case_hash",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    evaluation_id: Mapped[UUID] = mapped_column(ForeignKey("workflow_evaluations.id"))
    workspace_id: Mapped[UUID] = mapped_column()
    workflow_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(16))
    case_id: Mapped[str] = mapped_column(String(60))
    case_hash: Mapped[str] = mapped_column(String(16))
    rubric_hash: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    score: Mapped[float | None] = mapped_column(Float)
    result: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
