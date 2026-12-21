"""Repo rule files as context (15.1).

`runs.rule_files` is what the worker read once for the run: the workspace's rules, the repo's root
rule file and the folder files listed (`agentic_runtime.rules.RuleFiles`); NULL until read.
`workspaces.agent_rules` is the plain-text rules the workspace's team wrote for its agents.

Revision ID: 0060_rule_files
Revises: 0059_run_record
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0060_rule_files"
down_revision: str | None = "0059_run_record"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("rule_files", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("workspaces", sa.Column("agent_rules", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("workspaces", "agent_rules")
    op.drop_column("runs", "rule_files")
