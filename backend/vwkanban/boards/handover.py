"""Removing a user (`vwk user remove`, plan §3.7): the account is disabled, and each board
they own passes to its earliest-added editor, or viewer if it has no editor."""

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.models import User
from vwkanban.auth.tokens import end_tokens
from vwkanban.auth.users import end_sessions, lock_user
from vwkanban.boards.models import Board, BoardMember


@dataclass(frozen=True)
class Handover:
    board_id: uuid.UUID
    title: str
    new_owner: str


class BoardsWithoutHeir(Exception):
    """Owned boards nobody else can take over: the removal is refused."""

    def __init__(self, boards: list[tuple[uuid.UUID, str]]) -> None:
        super().__init__("boards without another member")
        self.boards = boards


async def _heir(db: AsyncSession, board_id: uuid.UUID, owner_id: uuid.UUID) -> User | None:
    return await db.scalar(
        select(User)
        .join(BoardMember, BoardMember.user_id == User.id)
        .where(
            BoardMember.board_id == board_id,
            BoardMember.user_id != owner_id,
            User.disabled_at.is_(None),
        )
        # Editors before viewers. NULL = added before dates were recorded, so earlier than
        # any date.
        .order_by(
            BoardMember.role == "viewer", BoardMember.added_at.asc().nulls_first(), User.username
        )
        .limit(1)
    )


async def remove_user(db: AsyncSession, user_id: uuid.UUID) -> list[Handover] | None:
    """Disables the user, ends their sessions, passes on the boards they own and takes them
    off every board. None if they are already disabled. Raises BoardsWithoutHeir, having
    changed nothing. The caller commits.

    Locks the user, then their boards: nobody can give them a board, and no board's members
    can change, until the commit."""
    if await lock_user(db, user_id) is None:
        return None
    boards = (
        await db.execute(
            select(Board.id, Board.title)
            .where(Board.id.in_(select(BoardMember.board_id).where(BoardMember.user_id == user_id)))
            .order_by(Board.id)
            .with_for_update(key_share=True)
        )
    ).all()
    # Read after the locks: another removal may just have made this user an owner.
    owned = set(
        await db.scalars(
            select(BoardMember.board_id).where(
                BoardMember.user_id == user_id, BoardMember.role == "owner"
            )
        )
    )
    heirs = [(b, await _heir(db, b.id, user_id)) for b in boards if b.id in owned]
    if orphans := [(b.id, b.title) for b, heir in heirs if heir is None]:
        raise BoardsWithoutHeir(orphans)

    for board, heir in heirs:
        await db.execute(
            update(BoardMember)
            .where(BoardMember.board_id == board.id, BoardMember.user_id == heir.id)
            .values(role="owner")
        )
    await db.execute(delete(BoardMember).where(BoardMember.user_id == user_id))
    await end_sessions(db, user_id)
    await end_tokens(db, user_id)
    await db.execute(update(User).where(User.id == user_id).values(disabled_at=func.now()))
    return [Handover(board.id, board.title, heir.username) for board, heir in heirs]
