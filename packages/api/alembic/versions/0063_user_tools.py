"""User-authored tools (15.4): a team's own HTTP or MCP endpoint, called by its agents.

`tool_connections` is the endpoint with its encrypted credential (as `connections` holds one); a
trigger refuses a change to what versions are published against (id, kind, `base_url`, auth,
header name). `custom_tools` is one row per tool, `custom_tool_versions` holds each version,
append-only (a trigger refuses `UPDATE` and `DELETE`, as `skill_versions` does), and
`custom_tool_publications` records which versions are published (append-only).
`runs.custom_tools` is the pins and snapshots a run was created with.

Revision ID: 0063_user_tools
Revises: 0062_skills
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0063_user_tools"
down_revision: str | None = "0062_skills"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONNECTIONS_FUNCTION = """
CREATE FUNCTION tool_connections_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
        OR NEW.connection_id IS DISTINCT FROM OLD.connection_id
        OR NEW.kind IS DISTINCT FROM OLD.kind
        OR NEW.base_url IS DISTINCT FROM OLD.base_url
        OR NEW.auth IS DISTINCT FROM OLD.auth
        OR NEW.header_name IS DISTINCT FROM OLD.header_name THEN
        RAISE EXCEPTION 'tool_connections: the endpoint of a connection never changes';
    END IF;
    RETURN NEW;
END
$$
"""
CONNECTIONS_TRIGGER = """
CREATE TRIGGER tool_connections_immutable BEFORE UPDATE ON tool_connections
    FOR EACH ROW EXECUTE FUNCTION tool_connections_immutable()
"""
VERSIONS_FUNCTION = """
CREATE FUNCTION custom_tool_versions_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'custom_tool_versions is append-only';
END
$$
"""
VERSIONS_TRIGGER = """
CREATE TRIGGER custom_tool_versions_append_only BEFORE UPDATE OR DELETE ON custom_tool_versions
    FOR EACH ROW EXECUTE FUNCTION custom_tool_versions_append_only()
"""
PUBLICATIONS_FUNCTION = """
CREATE FUNCTION custom_tool_publications_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'custom_tool_publications is append-only';
END
$$
"""
PUBLICATIONS_TRIGGER = """
CREATE TRIGGER custom_tool_publications_append_only
    BEFORE UPDATE OR DELETE ON custom_tool_publications
    FOR EACH ROW EXECUTE FUNCTION custom_tool_publications_append_only()
"""


def upgrade() -> None:
    op.create_table(
        "tool_connections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("connection_id", sa.String(48), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("auth", sa.String(16), nullable=False),
        sa.Column("header_name", sa.String(64), nullable=True),
        sa.Column("secret_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("key_hint", sa.String(8), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "workspace_id", "connection_id", name="uq_tool_connections_workspace_connection"
        ),
        sa.CheckConstraint("kind IN ('http', 'mcp')", name="ck_tool_connections_kind"),
        sa.CheckConstraint("auth IN ('none', 'bearer', 'header')", name="ck_tool_connections_auth"),
        sa.CheckConstraint(
            "auth <> 'header' OR header_name IS NOT NULL", name="ck_tool_connections_header"
        ),
    )
    op.execute(CONNECTIONS_FUNCTION)
    op.execute(CONNECTIONS_TRIGGER)
    op.create_table(
        "custom_tools",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("tool_id", sa.String(48), primary_key=True),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "custom_tool_versions",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("tool_id", sa.String(48), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("connection_id", sa.String(48), nullable=False),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("remote_tool", sa.String(128), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("input_schema", JSONB(), nullable=False),
        sa.Column("output_schema", JSONB(), nullable=True),
        sa.Column("annotations", JSONB(), nullable=True),
        sa.Column("writes", sa.Boolean(), nullable=False),
        sa.Column("reads_private", sa.Boolean(), nullable=False),
        sa.Column("reads_untrusted", sa.Boolean(), nullable=False),
        sa.Column("sends_out", sa.Boolean(), nullable=False),
        sa.Column("timeout_s", sa.Integer(), nullable=False),
        sa.Column("input_schema_sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "tool_id"],
            ["custom_tools.workspace_id", "custom_tools.tool_id"],
            name="fk_custom_tool_versions_tool",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "connection_id"],
            ["tool_connections.workspace_id", "tool_connections.connection_id"],
            name="fk_custom_tool_versions_connection",
        ),
        sa.CheckConstraint("version >= 1", name="ck_custom_tool_versions_version"),
        sa.CheckConstraint("NOT writes OR sends_out", name="ck_custom_tool_versions_writes_send"),
    )
    op.execute(VERSIONS_FUNCTION)
    op.execute(VERSIONS_TRIGGER)
    op.create_table(
        "custom_tool_publications",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("tool_id", sa.String(48), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "tool_id", "version"],
            [
                "custom_tool_versions.workspace_id",
                "custom_tool_versions.tool_id",
                "custom_tool_versions.version",
            ],
            name="fk_custom_tool_publications_version",
        ),
    )
    op.execute(PUBLICATIONS_FUNCTION)
    op.execute(PUBLICATIONS_TRIGGER)
    op.add_column(
        "runs", sa.Column("custom_tools", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("runs", "custom_tools")
    op.drop_table("custom_tool_publications")
    op.execute("DROP FUNCTION custom_tool_publications_append_only()")
    op.drop_table("custom_tool_versions")
    op.execute("DROP FUNCTION custom_tool_versions_append_only()")
    op.drop_table("custom_tools")
    op.drop_table("tool_connections")
    op.execute("DROP FUNCTION tool_connections_immutable()")
