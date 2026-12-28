"""Personal access tokens for AI agents (the MCP endpoint, design §3.8).

A token is `vwk_` + 32 random bytes; the DB stores its sha256, so it is shown once.
It acts as its user, with their board roles. Managed only with a session cookie (a token
can't make tokens), plus the password to make one, and from `vwk token`.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.attempts import confirm_password
from vwkanban.auth.deps import CurrentUser, Db
from vwkanban.auth.models import ApiToken, User
from vwkanban.auth.sessions import hash_token
from vwkanban.auth.users import lock_user
from vwkanban.auth.validation import PASSWORD_MAX
from vwkanban.errors import ApiError
from vwkanban.limit import limit_user

PREFIX = "vwk_"
MAX_TOKENS = 20  # per user
# `last_used_at` is written at most once per this interval (no write per request).
TOUCH_EVERY = timedelta(hours=1)

TokenName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class TokenIn(BaseModel):
    name: TokenName
    password: str = Field(max_length=PASSWORD_MAX)  # the user's own


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None


class NewToken(TokenOut):
    token: str  # shown once


async def create_token(db: AsyncSession, user_id: uuid.UUID, name: str) -> tuple[ApiToken, str]:
    """Inserts a token (caller commits). Raises ValueError at the per-user limit, or if the
    user is disabled. Under the user's lock, so two at once can't pass the limit, and none
    can appear while a password change or `vwk user remove` is deleting them."""
    if await lock_user(db, user_id) is None:
        raise ValueError("this user is disabled")
    count = await db.scalar(select(func.count()).where(ApiToken.user_id == user_id))
    if (count or 0) >= MAX_TOKENS:
        raise ValueError(f"at most {MAX_TOKENS} tokens; revoke one first")
    token = PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(user_id=user_id, name=name, token_hash=hash_token(token))
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row, token


async def list_tokens(db: AsyncSession, user_id: uuid.UUID) -> list[ApiToken]:
    rows = await db.scalars(
        select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.created_at)
    )
    return list(rows)


async def resolve_token(db: AsyncSession, token: str) -> tuple[User, ApiToken] | None:
    """The token's user (not disabled) and row, or None. Touches `last_used_at`."""
    if not token.startswith(PREFIX):
        return None
    row = (
        await db.execute(
            select(ApiToken, User)
            .join(User, User.id == ApiToken.user_id)
            .where(ApiToken.token_hash == hash_token(token), User.disabled_at.is_(None))
        )
    ).first()
    if row is None:
        return None
    api_token, user = row
    now = datetime.now(UTC)
    if api_token.last_used_at is None or api_token.last_used_at < now - TOUCH_EVERY:
        await db.execute(
            update(ApiToken).where(ApiToken.id == api_token.id).values(last_used_at=now)
        )
        await db.commit()
    return user, api_token


router = APIRouter(prefix="/auth/tokens", tags=["auth"])


def _out(row: ApiToken) -> TokenOut:
    return TokenOut.model_validate(row, from_attributes=True)


@router.get("")
async def get_tokens(user: CurrentUser, db: Db) -> list[TokenOut]:
    return [_out(t) for t in await list_tokens(db, user.id)]


@router.post("", status_code=201)
async def post_token(body: TokenIn, user: CurrentUser, db: Db, request: Request) -> NewToken:
    """Needs the password: a token outlives the session, so a stolen session can't make one."""
    limit_user(request.app.state.create_limit, user.id)
    checked = await confirm_password(request, db, user, body.password)
    locked = await lock_user(db, user.id)
    if locked is None or locked.password_hash != checked:
        raise ApiError(409, "conflict", "the password was just changed elsewhere")
    try:
        row, token = await create_token(db, user.id, body.name)
    except ValueError as e:
        raise ApiError(422, "validation", str(e)) from None
    out = NewToken(**_out(row).model_dump(), token=token)
    await db.commit()
    return out


@router.delete("/{token_id}", status_code=204)
async def delete_token(token_id: uuid.UUID, user: CurrentUser, db: Db) -> None:
    gone = await db.scalar(
        delete(ApiToken)
        .where(ApiToken.id == token_id, ApiToken.user_id == user.id)
        .returning(ApiToken.id)
    )
    if gone is None:
        raise ApiError(404, "not_found", "token not found")
    await db.commit()
