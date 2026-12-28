import logging
from collections.abc import Hashable

from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select

from vwkanban.auth.deps import AppSettings, CurrentUser, Db
from vwkanban.auth.models import User
from vwkanban.auth.passwords import hash_password, verify_password
from vwkanban.auth.sessions import (
    clear_session_cookie,
    cookie_name,
    create_session,
    delete_session,
    hash_token,
    set_session_cookie,
)
from vwkanban.auth.users import create_user, end_sessions, end_tokens, lock_user
from vwkanban.auth.validation import PASSWORD_MAX, check_password, normalize_username
from vwkanban.errors import ApiError
from vwkanban.sync.ws import CLOSE_NO_SESSION, CLOSE_RECONNECT

log = logging.getLogger("vwkanban.auth")

router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=PASSWORD_MAX)


class SignupBody(Credentials):
    @field_validator("username")
    @classmethod
    def _username(cls, v: str) -> str:
        return normalize_username(v)

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        return check_password(v)


class PasswordBody(BaseModel):
    current_password: str = Field(max_length=PASSWORD_MAX)
    new_password: str = Field(max_length=PASSWORD_MAX)

    @field_validator("new_password")
    @classmethod
    def _new_password(cls, v: str) -> str:
        return check_password(v)


class UserOut(BaseModel):
    id: str
    username: str


class AuthConfig(BaseModel):
    signup_enabled: bool


def _out(user: User) -> UserOut:
    return UserOut(id=str(user.id), username=user.username)


async def _start_session(
    request: Request, response: Response, db: Db, settings: AppSettings, user: User
) -> None:
    # Drop any session the browser already had (no session fixation, no orphans).
    await delete_session(db, request.cookies.get(cookie_name(settings)))
    token = await create_session(db, user.id)
    await db.commit()
    set_session_cookie(response, token, settings)


def _spend_attempt(request: Request, key: Hashable) -> None:
    """Counts a password check against the account, existing or not, before it is made (so
    many at once can't slip past). The caller gives it back if the password was right."""
    if request.app.state.login_limit.take(key):
        raise ApiError(429, "rate_limited", "too many attempts for this user, wait a minute")


def _log_failure(request: Request, what: str, user: User | None) -> None:
    # An unknown name isn't logged: people type their password there by mistake.
    host = request.client.host if request.client else "?"
    log.warning("%s for %s from %s", what, user.username if user else "an unknown user", host)


@router.get("/config")
async def auth_config(settings: AppSettings) -> AuthConfig:
    return AuthConfig(signup_enabled=settings.allow_signup)


@router.post("/login")
async def login(
    body: Credentials, request: Request, response: Response, db: Db, settings: AppSettings
) -> UserOut:
    name = body.username.strip().lower()
    _spend_attempt(request, name)
    found = user = await db.scalar(select(User).where(User.username == name))
    await db.commit()  # gives the connection back: the hash below may wait in a queue
    ok, new_hash = await verify_password(user.password_hash if user else None, body.password)
    if ok and user is not None and user.disabled_at is None:
        checked = user.password_hash
        user = await lock_user(db, user.id)
        # Changed while we were hashing: what we verified is the old password.
        if user is not None and user.password_hash != checked:
            user = None
    else:
        user = None  # a disabled user looks like a wrong password, hashing time included
    if user is None:
        _log_failure(request, "failed login", found)
        raise ApiError(401, "unauthenticated", "invalid username or password")
    request.app.state.login_limit.give_back(name)
    if new_hash:
        user.password_hash = new_hash
    await _start_session(request, response, db, settings, user)
    return _out(user)


@router.post("/signup")
async def signup(request: Request, response: Response, db: Db, settings: AppSettings) -> UserOut:
    # The flag is checked before the body is parsed, so signup looks absent (404) for any
    # request while it is off. A typed body param would be validated first (422).
    if not settings.allow_signup:
        raise ApiError(404, "not_found", "not found")
    try:
        body = SignupBody.model_validate_json(await request.body())
    except ValidationError as e:
        raise RequestValidationError(e.errors()) from None
    try:
        user = await create_user(db, body.username, body.password)
    except ValueError as e:  # the password is the username
        raise ApiError(422, "validation", f"password: {e}") from None
    if user is None:
        raise ApiError(409, "conflict", "username is taken")
    await _start_session(request, response, db, settings, user)
    return _out(user)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: Db, settings: AppSettings) -> None:
    # No session required: an expired or unknown cookie is still cleared (idempotent).
    token = request.cookies.get(cookie_name(settings))
    await delete_session(db, token)
    await db.commit()
    clear_session_cookie(response, settings)
    if token:
        request.app.state.hub.close_session(hash_token(token), CLOSE_NO_SESSION)


@router.post("/password", status_code=204)
async def change_password(
    body: PasswordBody,
    user: CurrentUser,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    db: Db,
    settings: AppSettings,
) -> None:
    """Changes your own password. Every session ends and every agent token is revoked, in
    case one was stolen; this browser gets a new session, so it stays logged in."""
    try:
        check_password(body.new_password, user.username)
    except ValueError as e:
        raise ApiError(422, "validation", f"new_password: {e}") from None
    checked = user.password_hash
    # Counted apart from logins, which strangers can use up: the owner can still change it.
    attempts = ("password", user.id)
    _spend_attempt(request, attempts)
    await db.commit()  # gives the connection back: the hashes below may wait in a queue
    ok, _ = await verify_password(checked, body.current_password)
    if not ok:
        _log_failure(request, "wrong current password", user)
        # Not 401: the session is fine, and clients take a 401 as "logged out".
        raise ApiError(403, "forbidden", "current password is wrong")
    request.app.state.login_limit.give_back(attempts)
    new_hash = await hash_password(body.new_password)
    locked = await lock_user(db, user.id)
    if locked is None or locked.password_hash != checked:
        raise ApiError(409, "conflict", "the password was just changed elsewhere")
    locked.password_hash = new_hash
    ended = await end_sessions(db, user.id)
    await end_tokens(db, user.id)
    token = await create_session(db, user.id)
    await db.commit()
    log.warning("%s changed their password", user.username)
    set_session_cookie(response, token, settings)
    hub, here = request.app.state.hub, hash_token(request.cookies[cookie_name(settings)])
    for session in ended:
        if session != here:
            hub.close_session(session, CLOSE_NO_SESSION)
    # This browser's tabs reconnect, once the response has brought the new cookie.
    background.add_task(hub.close_session, here, CLOSE_RECONNECT)


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return _out(user)
