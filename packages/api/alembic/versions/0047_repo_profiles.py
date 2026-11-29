"""The repo profile cache (9.1): `repo_profiles`, a repository at one commit as facts and a short
summary, keyed by workspace, repo, commit and profiler version, so every run at that commit
reuses it.

Revision ID: 0047_repo_profiles
Revises: 0046_send_back
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0047_repo_profiles"
down_revision: str | None = "0046_send_back"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repo_profiles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("repo", sa.String(255), nullable=False),
        sa.Column("sha", sa.String(40), nullable=False),
        sa.Column("profiler_version", sa.Integer(), nullable=False),
        sa.Column("facts", postgresql.JSONB(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("summary_provider", sa.String(32), nullable=True),
        sa.Column("summary_model", sa.String(128), nullable=True),
        sa.Column("summary_error", sa.String(64), nullable=True),
        sa.Column("built_by_run_id", sa.Uuid(), sa.ForeignKey("runs.id"), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "repo",
            "sha",
            "profiler_version",
            name="uq_repo_profiles_workspace_repo_sha_version",
        ),
    )
    op.create_index(
        "ix_repo_profiles_workspace_repo_created",
        "repo_profiles",
        ["workspace_id", "repo", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_repo_profiles_workspace_repo_created", table_name="repo_profiles")
    op.drop_table("repo_profiles")
