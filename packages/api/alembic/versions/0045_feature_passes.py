"""Long-running build (13.10): `workspace_policies.feature_passes`, the workspace's own limit on the
passes of a loop with `features`; NULL keeps the platform's.

Revision ID: 0045_feature_passes
Revises: 0044_workspace_breakers
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0045_feature_passes"
down_revision: str | None = "0044_workspace_breakers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workspace_policies", sa.Column("feature_passes", sa.Integer()))


def downgrade() -> None:
    op.drop_column("workspace_policies", "feature_passes")
