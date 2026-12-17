"""users.disabled_at and board_members.added_at (removing a user hands over their boards)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("board_members", sa.Column("added_at", sa.DateTime(timezone=True), nullable=True))
    # In a second step: adding the column with the default would date the existing rows too,
    # and they must stay NULL (added before dates were kept).
    op.alter_column("board_members", "added_at", server_default=sa.func.now())


def downgrade() -> None:
    op.drop_column("board_members", "added_at")
    op.drop_column("users", "disabled_at")
