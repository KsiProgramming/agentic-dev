"""Workspace templates (9.9): stored workflow versions offered as templates.

`workspace_templates` points at a `(workflow_id, version)` and keeps no spec; a workflow has one
live row (a partial unique index), withdrawn rows stay as the history. `workspace_template_hidden`
holds the versions a person hid. 15.2 builds "Publish as template" on the same table.

Revision ID: 0054_workspace_templates
Revises: 0053_run_ratings
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0054_workspace_templates"
down_revision: str | None = "0053_run_ratings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VERSION_KEY = ["workspace_id", "workflow_id", "version"]
VERSION_REF = [
    "workflow_versions.workspace_id",
    "workflow_versions.workflow_id",
    "workflow_versions.version",
]


def upgrade() -> None:
    op.create_table(
        "workspace_templates",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "promoted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(VERSION_KEY, VERSION_REF, name="fk_workspace_templates_version"),
    )
    op.create_index(
        "uq_workspace_templates_live",
        "workspace_templates",
        ["workspace_id", "workflow_id"],
        unique=True,
        postgresql_where=sa.text("withdrawn_at IS NULL"),
    )
    op.create_table(
        "workspace_template_hidden",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "hidden_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint(*VERSION_KEY),
        sa.ForeignKeyConstraint(
            VERSION_KEY, VERSION_REF, name="fk_workspace_template_hidden_version"
        ),
    )


def downgrade() -> None:
    op.drop_table("workspace_template_hidden")
    op.drop_index("uq_workspace_templates_live", table_name="workspace_templates")
    op.drop_table("workspace_templates")
