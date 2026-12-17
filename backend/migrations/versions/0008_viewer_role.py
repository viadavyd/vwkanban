"""board_members.role may be 'viewer' (a read-only member)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("board_members_role", "board_members", type_="check")
    op.create_check_constraint(
        "board_members_role", "board_members", "role IN ('owner', 'editor', 'viewer')"
    )


def downgrade() -> None:
    # The old app knows no read-only member: viewers stay on their boards, as editors.
    op.execute("UPDATE board_members SET role = 'editor' WHERE role = 'viewer'")
    op.drop_constraint("board_members_role", "board_members", type_="check")
    op.create_check_constraint("board_members_role", "board_members", "role IN ('owner', 'editor')")
