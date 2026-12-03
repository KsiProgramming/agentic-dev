"""Runtime adaptation at checkpoints (9.8).

`run_spec_revisions` holds the revisions of a run's spec, append only like `workflow_versions` (a
trigger refuses an update or a delete). `runs` gains the revision it is on (`spec_revision`, 1 for
every run so far), a copy of the latest revision's spec (`current_spec`), how many adaptations it
has taken and the task-count baselines frozen when it was created. `architect_drafts.kind` allows
`adaptation`, with the run it adapts and its checkpoint. A workspace's policy gains `adapt_runs`
(off by default) and `max_adaptations`.

Revision ID: 0051_runtime_adaptation
Revises: 0050_architect_modes
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0051_runtime_adaptation"
down_revision: str | None = "0050_architect_modes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = """
CREATE FUNCTION run_spec_revisions_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'run_spec_revisions is append-only';
END;
$$
"""

TRIGGER = """
CREATE TRIGGER run_spec_revisions_append_only BEFORE UPDATE OR DELETE ON run_spec_revisions
    FOR EACH ROW EXECUTE FUNCTION run_spec_revisions_append_only()
"""


def upgrade() -> None:
    op.create_table(
        "run_spec_revisions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("base_revision", sa.Integer(), nullable=False),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("ops", postgresql.JSONB(), nullable=False),
        sa.Column("adaptation_id", sa.Uuid(), sa.ForeignKey("architect_drafts.id")),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("run_id", "revision", name="uq_run_spec_revisions_run_id_revision"),
    )
    op.execute(APPEND_ONLY)
    op.execute(TRIGGER)
    op.add_column(
        "runs", sa.Column("spec_revision", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column("runs", sa.Column("current_spec", postgresql.JSONB(), nullable=True))
    op.add_column(
        "runs", sa.Column("adaptations", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("runs", sa.Column("plan_baselines", postgresql.JSONB(), nullable=True))
    op.drop_constraint("ck_architect_drafts_kind", "architect_drafts", type_="check")
    op.alter_column(
        "architect_drafts",
        "kind",
        type_=sa.String(16),
        existing_type=sa.String(8),
        existing_server_default="goal",
    )
    op.create_check_constraint(
        "ck_architect_drafts_kind",
        "architect_drafts",
        "kind IN ('goal', 'message', 'adaptation')",
    )
    op.add_column(
        "architect_drafts",
        sa.Column("run_id_adapted", sa.Uuid(), sa.ForeignKey("runs.id"), nullable=True),
    )
    op.add_column("architect_drafts", sa.Column("checkpoint", postgresql.JSONB(), nullable=True))
    op.add_column(
        "workspace_policies",
        sa.Column("adapt_runs", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("workspace_policies", sa.Column("max_adaptations", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("workspace_policies", "max_adaptations")
    op.drop_column("workspace_policies", "adapt_runs")
    op.drop_column("architect_drafts", "checkpoint")
    op.drop_column("architect_drafts", "run_id_adapted")
    op.execute(
        "DELETE FROM architect_draft_events WHERE draft_id IN "
        "(SELECT id FROM architect_drafts WHERE kind = 'adaptation')"
    )
    op.execute("DELETE FROM architect_drafts WHERE kind = 'adaptation'")
    op.drop_constraint("ck_architect_drafts_kind", "architect_drafts", type_="check")
    op.alter_column(
        "architect_drafts",
        "kind",
        type_=sa.String(8),
        existing_type=sa.String(16),
        existing_server_default="goal",
    )
    op.create_check_constraint(
        "ck_architect_drafts_kind", "architect_drafts", "kind IN ('goal', 'message')"
    )
    op.drop_column("runs", "plan_baselines")
    op.drop_column("runs", "adaptations")
    op.drop_column("runs", "current_spec")
    op.drop_column("runs", "spec_revision")
    op.execute("DROP TRIGGER run_spec_revisions_append_only ON run_spec_revisions")
    op.execute("DROP FUNCTION run_spec_revisions_append_only()")
    op.drop_table("run_spec_revisions")
