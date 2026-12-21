"""Skills (15.3): published, versioned know-how an agent loads when its task matches.

`skills` is one row per skill (its id is the `SKILL.md`'s `name`), `skill_versions` holds each
version, append-only (a trigger refuses `UPDATE` and `DELETE`, as `workflow_versions` does), and
`skill_publications` records which versions are published (append-only, as 6.6). `runs.skills`
is the skill versions a run was created with, by node id, so a resume or a rerun tells the same.

Revision ID: 0062_skills
Revises: 0061_published_templates
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0062_skills"
down_revision: str | None = "0061_published_templates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VERSIONS_FUNCTION = """
CREATE FUNCTION skill_versions_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'skill_versions is append-only';
END
$$
"""
VERSIONS_TRIGGER = """
CREATE TRIGGER skill_versions_append_only BEFORE UPDATE OR DELETE ON skill_versions
    FOR EACH ROW EXECUTE FUNCTION skill_versions_append_only()
"""
PUBLICATIONS_FUNCTION = """
CREATE FUNCTION skill_publications_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'skill_publications is append-only';
END
$$
"""
PUBLICATIONS_TRIGGER = """
CREATE TRIGGER skill_publications_append_only BEFORE UPDATE OR DELETE ON skill_publications
    FOR EACH ROW EXECUTE FUNCTION skill_publications_append_only()
"""


def upgrade() -> None:
    op.create_table(
        "skills",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("skill_id", sa.String(64), primary_key=True),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "skill_versions",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("skill_id", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("files", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("tools", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "skill_id"],
            ["skills.workspace_id", "skills.skill_id"],
            name="fk_skill_versions_skill",
        ),
        sa.CheckConstraint("version >= 1", name="ck_skill_versions_version"),
    )
    op.execute(VERSIONS_FUNCTION)
    op.execute(VERSIONS_TRIGGER)
    op.create_table(
        "skill_publications",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("skill_id", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "skill_id", "version"],
            [
                "skill_versions.workspace_id",
                "skill_versions.skill_id",
                "skill_versions.version",
            ],
            name="fk_skill_publications_version",
        ),
    )
    op.execute(PUBLICATIONS_FUNCTION)
    op.execute(PUBLICATIONS_TRIGGER)
    op.add_column(
        "runs", sa.Column("skills", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("runs", "skills")
    op.drop_table("skill_publications")
    op.execute("DROP FUNCTION skill_publications_append_only()")
    op.drop_table("skill_versions")
    op.execute("DROP FUNCTION skill_versions_append_only()")
    op.drop_table("skills")
