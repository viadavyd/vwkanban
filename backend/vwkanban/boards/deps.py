"""Board access. Every route touching a board depends on `require_member` (or
`require_owner`). A non-member gets 404, so board ids don't reveal which boards exist."""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.deps import CurrentUser, Db
from vwkanban.auth.models import User
from vwkanban.boards.models import Board, BoardMember
from vwkanban.errors import ApiError


@dataclass(frozen=True)
class Membership:
    board: Board
    user: User
    role: str


async def load_membership(db: AsyncSession, board_id: uuid.UUID, user: User) -> Membership | None:
    """`user`'s membership of the board, or None (no such board, or not a member)."""
    row = (
        await db.execute(
            select(Board, BoardMember.role)
            .join(BoardMember, BoardMember.board_id == Board.id)
            .where(Board.id == board_id, BoardMember.user_id == user.id)
        )
    ).first()
    return None if row is None else Membership(board=row[0], user=user, role=row[1])


async def member_role(db: AsyncSession, board_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    """The user's current role, None if not a member. Cheap (one indexed row, no board
    load): it runs for every op."""
    return await db.scalar(
        select(BoardMember.role).where(
            BoardMember.board_id == board_id, BoardMember.user_id == user_id
        )
    )


def refuse_viewer(role: str, extra: dict | None = None) -> None:
    """403 for a viewer: every write to a board's content goes through this."""
    if role == "viewer":
        raise ApiError(403, "forbidden", "you can only view this board", extra)


async def require_member(board_id: uuid.UUID, user: CurrentUser, db: Db) -> Membership:
    member = await load_membership(db, board_id, user)
    if member is None:
        raise ApiError(404, "not_found", "board not found")
    return member


Member = Annotated[Membership, Depends(require_member)]


async def require_owner(member: Member) -> Membership:
    if member.role != "owner":
        raise ApiError(403, "forbidden", "only the board owner can do this")
    return member


async def lock_membership(db: AsyncSession, owner: Membership) -> None:
    """Locks the board's member list until the transaction ends, and re-checks the owner:
    `vwk user remove` may have passed the board on since the access check. Every change
    to who is on an existing board takes this lock (the board's row); one that also needs
    `sync/ops.py::board_lock` takes that first, as ops do."""
    board_id = owner.board.id
    await db.execute(select(Board.id).where(Board.id == board_id).with_for_update(key_share=True))
    role = await db.scalar(
        select(BoardMember.role).where(
            BoardMember.board_id == board_id, BoardMember.user_id == owner.user.id
        )
    )
    if role is None:
        raise ApiError(404, "not_found", "board not found")
    if role != "owner":
        raise ApiError(403, "forbidden", "only the board owner can do this")


Owner = Annotated[Membership, Depends(require_owner)]
