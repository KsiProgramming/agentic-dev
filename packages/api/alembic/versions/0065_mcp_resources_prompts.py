"""MCP resources and prompts in flows (15.9): `runs.mcp_resources` and `runs.prompts`, the grants
and prompt pins a run was created with, and the registry of team prompts.

`prompts` is one row per prompt, `prompt_versions` holds each version, append only (a trigger
refuses `UPDATE` and `DELETE`), and `prompt_publications` records which versions are published
(append only, as skills).

Revision ID: 0065_mcp_resources_prompts
Revises: 0064_definition_drafts
Create Date: 2026-12-24
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0065_mcp_resources_prompts"
down_revision: str | None = "0064_definition_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _append_only(table: str) -> None:
    op.execute(
        f"""
        CREATE FUNCTION {table}_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '{table} is append-only';
        END
        $$
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION {table}_append_only()
        """
    )


def _created(name: str = "created_at") -> sa.Column[datetime]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "prompts",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("prompt_id", sa.String(64), primary_key=True),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        _created(),
    )
    op.create_table(
        "prompt_versions",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("prompt_id", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("arguments", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source", JSONB(), nullable=False),
        _created(),
        sa.ForeignKeyConstraint(
            ["workspace_id", "prompt_id"],
            ["prompts.workspace_id", "prompts.prompt_id"],
            name="fk_prompt_versions_prompt",
        ),
        sa.CheckConstraint("version >= 1", name="ck_prompt_versions_version"),
    )
    _append_only("prompt_versions")
    op.create_table(
        "prompt_publications",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("prompt_id", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        _created("published_at"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "prompt_id", "version"],
            [
                "prompt_versions.workspace_id",
                "prompt_versions.prompt_id",
                "prompt_versions.version",
            ],
            name="fk_prompt_publications_version",
        ),
    )
    _append_only("prompt_publications")
    op.add_column("runs", sa.Column("mcp_resources", JSONB(), nullable=True))
    op.add_column("runs", sa.Column("prompts", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "prompts")
    op.drop_column("runs", "mcp_resources")
    for table in ("prompt_publications", "prompt_versions"):
        op.drop_table(table)
        op.execute(f"DROP FUNCTION {table}_append_only()")
    op.drop_table("prompts")
