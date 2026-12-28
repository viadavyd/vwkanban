import uuid

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.models import ApiToken, Session, User
from vwkanban.auth.passwords import hash_password
from vwkanban.auth.validation import check_password, normalize_username


async def create_user(db: AsyncSession, username: str, password: str) -> User | None:
    """Validates, hashes and inserts. Returns None if the name is taken (caller commits).
    Raises ValueError for an invalid username or password."""
    name = normalize_username(username)
    password_hash = await hash_password(check_password(password, name))
    user_id = await db.scalar(
        insert(User)
        .values(username=name, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id)
    )
    return None if user_id is None else await db.get_one(User, user_id)


async def find_user(db: AsyncSession, username: str) -> User | None:
    return await db.scalar(select(User).where(User.username == username.strip().lower()))


async def lock_user(db: AsyncSession, user_id: uuid.UUID, *, share: bool = False) -> User | None:
    """Re-reads the user under a row lock (until the transaction ends); None if they are
    disabled. Logging in, changing the password and removing the user all take it, so a
    login that checked the old password can't start a session after the others ended them
    all. `share` is for giving the user a board: it only waits for those three.

    Lock order: the user, then boards (by id). The lock is FOR NO KEY UPDATE (or FOR
    SHARE), so it doesn't block inserts that only reference the user (an op's card and
    event), which already hold a board's lock."""
    return await db.scalar(
        select(User)
        .where(User.id == user_id, User.disabled_at.is_(None))
        .with_for_update(read=share, key_share=not share)
        .execution_options(populate_existing=True)
    )


async def end_sessions(db: AsyncSession, user_id: uuid.UUID) -> list[str]:
    """Deletes the user's sessions; returns their ids (caller commits)."""
    ended = await db.scalars(
        delete(Session).where(Session.user_id == user_id).returning(Session.id)
    )
    return list(ended)


async def end_tokens(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Deletes all of the user's agent tokens (caller commits)."""
    await db.execute(delete(ApiToken).where(ApiToken.user_id == user_id))


async def set_password(db: AsyncSession, user: User, password: str) -> None:
    """Changes the password, logs the user out everywhere and revokes their agent tokens
    (caller commits)."""
    user.password_hash = await hash_password(check_password(password, user.username))
    await end_sessions(db, user.id)
    await end_tokens(db, user.id)
