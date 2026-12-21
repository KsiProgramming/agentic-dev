"""Templates as published workflows (15.2).

`workspace_templates` gains the fields of a template a person published: `origin` (`promoted`, the
rows 9.9 made, or `published`), `name`, `description`, `icon`, `parameters` (bound to the version's
spec by path), `template_version` (1, 2, ... per workflow), `published_at` and `withdrawn_reason`.
Withdrawn rows stay as the template's history. (A run of a published template keeps its values in
`runs.template_parameters`, which 0013 added, as `{template_version, values}`.)

Revision ID: 0061_published_templates
Revises: 0060_rule_files
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0061_published_templates"
down_revision: str | None = "0060_rule_files"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspace_templates",
        sa.Column("origin", sa.String(16), server_default="promoted", nullable=False),
    )
    op.add_column("workspace_templates", sa.Column("name", sa.String(80), nullable=True))
    op.add_column("workspace_templates", sa.Column("description", sa.String(500), nullable=True))
    op.add_column("workspace_templates", sa.Column("icon", sa.String(32), nullable=True))
    op.add_column(
        "workspace_templates",
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("workspace_templates", sa.Column("template_version", sa.Integer(), nullable=True))
    op.add_column(
        "workspace_templates",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "workspace_templates", sa.Column("withdrawn_reason", sa.String(32), nullable=True)
    )
    op.create_check_constraint(
        "ck_workspace_templates_origin",
        "workspace_templates",
        "origin IN ('promoted', 'published')",
    )
    op.create_index(
        "uq_workspace_templates_template_version",
        "workspace_templates",
        ["workspace_id", "workflow_id", "template_version"],
        unique=True,
        postgresql_where=sa.text("template_version IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_workspace_templates_template_version", table_name="workspace_templates")
    op.drop_constraint("ck_workspace_templates_origin", "workspace_templates", type_="check")
    for column in (
        "withdrawn_reason",
        "published_at",
        "template_version",
        "parameters",
        "icon",
        "description",
        "name",
        "origin",
    ):
        op.drop_column("workspace_templates", column)
