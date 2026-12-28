"""The quality gate on publishing (17.3): the golden cases and rubric of a stored workflow, its
evaluations and their results, what the gate said of each publication and template, and the
evaluation a run belongs to.

`evaluation_results` is append only (a trigger refuses `UPDATE` and `DELETE`). The new columns are
nullable, so what was published before reads as "Not evaluated".

Revision ID: 0066_workflow_evaluations
Revises: 0065_mcp_resources_prompts
Create Date: 2026-12-27
"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0066_workflow_evaluations"
down_revision: str | None = "0065_mcp_resources_prompts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _created(name: str = "created_at") -> sa.Column[datetime]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _at(name: str) -> sa.Column[datetime]:
    return sa.Column(name, sa.DateTime(timezone=True))


def _of_workflow(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["workspace_id", "workflow_id"],
        ["workflows.workspace_id", "workflows.id"],
        name=f"fk_{table}_workflow",
    )


def upgrade() -> None:
    op.create_table(
        "workflow_cases",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("workflow_id", sa.String(64), primary_key=True),
        sa.Column("case_id", sa.String(60), primary_key=True),
        sa.Column("definition", JSONB(), nullable=False),
        sa.Column("hash", sa.String(16), nullable=False),
        _created(),
        _created("updated_at"),
        _of_workflow("workflow_cases"),
    )
    op.create_table(
        "workflow_rubrics",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("workflow_id", sa.String(64), primary_key=True),
        sa.Column("rubric", JSONB(), nullable=False),
        sa.Column("hash", sa.String(16), nullable=False),
        _created("updated_at"),
        _of_workflow("workflow_rubrics"),
    )
    op.create_table(
        "workflow_evaluations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("previous_version", sa.Integer()),
        sa.Column("target", sa.String(16), nullable=False),
        sa.Column("cases", JSONB(), nullable=False),
        sa.Column("rubric", JSONB()),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column(
            "copilot_connection_id",
            sa.Uuid(),
            sa.ForeignKey("github_user_connections.id", ondelete="SET NULL"),
        ),
        sa.Column("copilot_login", sa.String(255)),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("failure", sa.String(32)),
        sa.Column("before", JSONB(), server_default="{}", nullable=False),
        sa.Column("current", JSONB()),
        _created(),
        _at("enqueued_at"),
        _at("started_at"),
        _at("finished_at"),
        sa.Column("worker_id", sa.String(128)),
        _at("lease_expires_at"),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        _at("cancel_requested_at"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'waiting', 'completed', 'failed', 'cancelled')",
            name="ck_workflow_evaluations_status",
        ),
        sa.CheckConstraint(
            "target IN ('composite', 'template')", name="ck_workflow_evaluations_target"
        ),
        _of_workflow("workflow_evaluations"),
    )
    op.create_index(
        "ix_workflow_evaluations_workflow",
        "workflow_evaluations",
        ["workspace_id", "workflow_id", "version", "created_at"],
    )
    # One evaluation of a workflow at a time.
    op.create_index(
        "uq_workflow_evaluations_live",
        "workflow_evaluations",
        ["workspace_id", "workflow_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'waiting')"),
    )
    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "evaluation_id", sa.Uuid(), sa.ForeignKey("workflow_evaluations.id"), nullable=False
        ),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("case_id", sa.String(60), nullable=False),
        sa.Column("case_hash", sa.String(16), nullable=False),
        sa.Column("rubric_hash", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("score", sa.Float()),
        sa.Column("result", JSONB(), nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("runs.id")),
        _created(),
        sa.UniqueConstraint(
            "evaluation_id", "side", "case_id", "attempt", name="uq_evaluation_results_attempt"
        ),
    )
    op.create_index(
        "ix_evaluation_results_version",
        "evaluation_results",
        ["workspace_id", "workflow_id", "version", "case_hash"],
    )
    op.execute(
        """
        CREATE FUNCTION evaluation_results_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'evaluation_results is append-only';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER evaluation_results_append_only BEFORE UPDATE OR DELETE ON evaluation_results
            FOR EACH ROW EXECUTE FUNCTION evaluation_results_append_only()
        """
    )
    op.add_column("workflow_publications", sa.Column("gate", JSONB()))
    op.add_column("workspace_templates", sa.Column("gate", JSONB()))
    op.add_column("runs", sa.Column("evaluation", JSONB()))


def downgrade() -> None:
    op.drop_column("runs", "evaluation")
    op.drop_column("workspace_templates", "gate")
    op.drop_column("workflow_publications", "gate")
    op.drop_table("evaluation_results")
    op.execute("DROP FUNCTION evaluation_results_append_only()")
    op.drop_table("workflow_evaluations")
    op.drop_table("workflow_rubrics")
    op.drop_table("workflow_cases")
