"""Password checks: counted per account before they are made, failures logged."""

import logging
from collections.abc import Hashable

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.models import User
from vwkanban.auth.passwords import verify_password
from vwkanban.errors import ApiError

log = logging.getLogger("vwkanban.auth")


def spend_attempt(request: Request, key: Hashable) -> None:
    """Counts a password check against the account, existing or not, before it is made (so
    many at once can't slip past). The caller gives it back if the password was right."""
    if request.app.state.login_limit.take(key):
        raise ApiError(429, "rate_limited", "too many attempts for this user, wait a minute")


def log_failure(request: Request, what: str, user: User | None) -> None:
    # An unknown name isn't logged: people type their password there by mistake.
    host = request.client.host if request.client else "?"
    log.warning("%s for %s from %s", what, user.username if user else "an unknown user", host)


async def confirm_password(request: Request, db: AsyncSession, user: User, password: str) -> str:
    """Asks a logged-in user for their password again: a stolen session isn't enough. 403 if
    it is wrong. Ends the transaction; returns the hash that was checked, for the caller to
    compare under `lock_user` (the password may be changed meanwhile)."""
    # Counted apart from logins, which strangers can use up: the owner can still act.
    attempts = ("password", user.id)
    checked = user.password_hash
    spend_attempt(request, attempts)
    await db.commit()  # gives the connection back: the hash below may wait in a queue
    ok, _ = await verify_password(checked, password)
    if not ok or checked is None:
        log_failure(request, "wrong current password", user)
        # Not 401: the session is fine, and clients take a 401 as "logged out".
        raise ApiError(403, "forbidden", "current password is wrong")
    request.app.state.login_limit.give_back(attempts)
    return checked
