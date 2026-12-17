import uuid

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.models import Session, User
from vwkanban.auth.passwords import hash_password
from vwkanban.auth.validation import check_password, normalize_username


async def create_user(db: AsyncSession, username: str, password: str) -> User | None:
    """Validates, hashes and inserts. Returns None if the name is taken (caller commits).
    Raises ValueError for an invalid username or password."""
    name = normalize_username(username)
    password_hash = await hash_password(check_password(password))
    user_id = await db.scalar(
        insert(User)
        .values(username=name, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id)
    )
    return None if user_id is None else await db.get_one(User, user_id)


async def find_user(db: AsyncSession, username: str) -> User | None:
    return await db.scalar(select(User).where(User.username == username.strip().lower()))


async def lock_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Re-reads the user under a row lock (until the transaction ends). Logging in and
    changing the password both take it, so a login that checked the old password can't
    start a session after the change ended them all.

    The lock is FOR NO KEY UPDATE: it doesn't block inserts that only reference the user
    (an op's card and event), which already hold a board's lock."""
    return await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )


async def end_sessions(db: AsyncSession, user_id: uuid.UUID, keep: str = "") -> list[str]:
    """Deletes the user's sessions except `keep`; returns their ids (caller commits)."""
    ended = await db.scalars(
        delete(Session).where(Session.user_id == user_id, Session.id != keep).returning(Session.id)
    )
    return list(ended)


async def set_password(db: AsyncSession, user: User, password: str) -> None:
    """Changes the password and logs the user out everywhere (caller commits)."""
    user.password_hash = await hash_password(check_password(password))
    await end_sessions(db, user.id)
