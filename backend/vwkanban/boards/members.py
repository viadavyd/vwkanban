"""Board sharing (plan §3.1): list for members; add, remove and change roles for
the owner. Removing a member closes their open sockets on the board (4403); a new role is
sent to them (`role`)."""

import uuid
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from vwkanban.auth.deps import Db
from vwkanban.auth.models import User
from vwkanban.auth.users import find_user, lock_user
from vwkanban.boards.deps import Member, Owner, lock_membership
from vwkanban.boards.models import MAX_MEMBERS, BoardMember
from vwkanban.boards.schemas import MemberOut
from vwkanban.errors import ApiError
from vwkanban.limit import limit_user
from vwkanban.sync.ops import board_lock
from vwkanban.sync.ws import CLOSE_NOT_MEMBER

router = APIRouter(prefix="/boards", tags=["members"])


class MemberIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class RoleIn(BaseModel):
    role: Literal["editor", "viewer"]


async def _members(db: Db, board_id: uuid.UUID) -> list[MemberOut]:
    rows = await db.execute(
        select(User.id, User.username, BoardMember.role)
        .join(BoardMember, BoardMember.user_id == User.id)
        .where(BoardMember.board_id == board_id)
        .order_by(User.username)
    )
    return [MemberOut(user_id=r.id, username=r.username, role=r.role) for r in rows]


@router.get("/{board_id}/members")
async def list_members(member: Member, db: Db) -> list[MemberOut]:
    return await _members(db, member.board.id)


@router.post("/{board_id}/members", status_code=201)
async def add_member(body: MemberIn, owner: Owner, db: Db, request: Request) -> MemberOut:
    limit_user(request.app.state.create_limit, owner.user.id)  # also: it tells which names exist
    user = await find_user(db, body.username)
    if user is not None:
        user = await lock_user(db, user.id, share=True)  # None if they are disabled
    if user is None:
        raise ApiError(404, "not_found", f"no user named {body.username.strip()!r}")
    await lock_membership(db, owner)
    count = await db.scalar(select(func.count()).where(BoardMember.board_id == owner.board.id))
    if (count or 0) >= MAX_MEMBERS:
        raise ApiError(422, "validation", f"a board has at most {MAX_MEMBERS} members")
    added = await db.scalar(
        insert(BoardMember)
        .values(board_id=owner.board.id, user_id=user.id, role="editor")
        .on_conflict_do_nothing()
        .returning(BoardMember.user_id)
    )
    if added is None:
        raise ApiError(409, "conflict", f"{user.username} is already a member")
    await db.commit()
    return MemberOut(user_id=user.id, username=user.username, role="editor")


@router.patch("/{board_id}/members/{user_id}")
async def change_role(
    user_id: uuid.UUID, body: RoleIn, owner: Owner, db: Db, request: Request
) -> MemberOut:
    """Under the board lock up to the `role` message: an op is applied before the change or
    sees it, and a socket joining now gets the new role in its welcome or this message."""
    await db.commit()  # no DB connection held while waiting for the board (as in apply_op)
    async with board_lock(owner.board.id):
        await lock_membership(db, owner)
        member = (
            await db.execute(
                select(User.username, BoardMember.role)
                .join(BoardMember, BoardMember.user_id == User.id)
                .where(BoardMember.board_id == owner.board.id, BoardMember.user_id == user_id)
            )
        ).first()
        if member is None:
            raise ApiError(404, "not_found", "not a member of this board")
        if member.role == "owner":
            raise ApiError(422, "validation", "the board owner's role can't be changed")
        await db.execute(
            update(BoardMember)
            .where(BoardMember.board_id == owner.board.id, BoardMember.user_id == user_id)
            .values(role=body.role)
        )
        await db.commit()
        if member.role != body.role:
            request.app.state.hub.send_user(
                owner.board.id, user_id, {"t": "role", "role": body.role}
            )
    return MemberOut(user_id=user_id, username=member.username, role=body.role)


@router.delete("/{board_id}/members/{user_id}", status_code=204)
async def remove_member(user_id: uuid.UUID, owner: Owner, db: Db, request: Request) -> None:
    """Under the board lock up to closing the sockets: one that is joining now is either
    already there to be closed, or finds that its user is no longer a member."""
    await db.commit()  # no DB connection held while waiting for the board (as in apply_op)
    async with board_lock(owner.board.id):
        await lock_membership(db, owner)
        role = await db.scalar(
            select(BoardMember.role).where(
                BoardMember.board_id == owner.board.id, BoardMember.user_id == user_id
            )
        )
        if role is None:
            raise ApiError(404, "not_found", "not a member of this board")
        if role == "owner":
            raise ApiError(422, "validation", "the board owner can't be removed")
        await db.execute(
            delete(BoardMember).where(
                BoardMember.board_id == owner.board.id, BoardMember.user_id == user_id
            )
        )
        await db.commit()
        request.app.state.hub.close_user(owner.board.id, user_id, CLOSE_NOT_MEMBER)
