"""Definitions drafted from a Markdown file (15.5): `definition_drafts`, a queued worker job whose
cost belongs to the workspace, and `definition_draft_events`, its agent events, append only (a
trigger refuses `UPDATE` and `DELETE`). The stored file is the redacted text.

Revision ID: 0064_definition_drafts
Revises: 0063_user_tools
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0064_definition_drafts"
down_revision: str | None = "0063_user_tools"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS_FUNCTION = """
CREATE FUNCTION definition_draft_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'definition_draft_events is append-only';
END
$$
"""
EVENTS_TRIGGER = """
CREATE TRIGGER definition_draft_events_append_only BEFORE UPDATE OR DELETE
    ON definition_draft_events
    FOR EACH ROW EXECUTE FUNCTION definition_draft_events_append_only()
"""


def upgrade() -> None:
    op.create_table(
        "definition_drafts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("file", postgresql.JSONB(), nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=True),
        sa.Column("workflow_version", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column(
            "copilot_connection_id",
            sa.Uuid(),
            sa.ForeignKey("github_user_connections.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("failure", sa.String(32), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("saved", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("usage", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_id", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('tool', 'skill', 'template')", name="ck_definition_drafts_kind"
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'nothing_found', 'failed')",
            name="ck_definition_drafts_status",
        ),
    )
    op.create_index(
        "ix_definition_drafts_live_lease",
        "definition_drafts",
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index(
        "ix_definition_drafts_workspace_created",
        "definition_drafts",
        ["workspace_id", "created_at"],
    )
    op.create_table(
        "definition_draft_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("draft_id", sa.Uuid(), sa.ForeignKey("definition_drafts.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("draft_id", "seq", name="uq_definition_draft_events_draft_id_seq"),
    )
    op.execute(EVENTS_FUNCTION)
    op.execute(EVENTS_TRIGGER)


def downgrade() -> None:
    op.drop_table("definition_draft_events")
    op.execute("DROP FUNCTION definition_draft_events_append_only()")
    op.drop_index("ix_definition_drafts_workspace_created", table_name="definition_drafts")
    op.drop_index("ix_definition_drafts_live_lease", table_name="definition_drafts")
    op.drop_table("definition_drafts")
