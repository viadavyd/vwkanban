"""Board WebSocket `/api/boards/{id}/ws` (plan §3.2).

Handshake: Origin (4400), session cookie (4401), board (4404) and membership (4403) are
checked before the socket is registered or sent anything. Browsers can't read the status
of a refused upgrade, so a failed check accepts and closes at once with its code.

Then the client sends `hello{client_id, last_seq}`. Under the board's op lock the server
registers the socket and sends `welcome{seq, user_id, role, presence, cursors}` followed by the
missed events (or `resync` when they're no longer in the log), so live events follow with no gap.
A role change later arrives as `role{role}` (boards/members.py).
`cursor{card_id}` says which card this tab has selected; the board's other sockets get
`cursor{client_id, user_id, username, card_id}` (shared cursors, no DB). It counts
toward the rate limit like an op.
`op`s go through `apply_op`, the same path as `POST /ops`: the event is broadcast to the
board, then the sender gets `ack{op_id, seq}` or `reject{op_id, code, message, current}`.

A reader task timestamps arrivals for the rate limit (over 50 ops/s → 4429) while ops are
applied one at a time, in order, by the handler.

The handshake is the only per-socket session check, so `watch_sessions` re-checks every open
socket's session in the background: `vwk user passwd` revokes them from another process.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections import Counter
from collections.abc import Sequence

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy import Text, cast, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from vwkanban.auth.origin import origin_allowed
from vwkanban.auth.sessions import cookie_name, hash_token, live_sessions, resolve_session
from vwkanban.boards.deps import Membership, load_membership, member_role
from vwkanban.boards.models import Board
from vwkanban.errors import BAD_VALUE, ApiError, is_bad_value
from vwkanban.sync.hub import Conn, Hub, dump
from vwkanban.sync.models import BoardEvent
from vwkanban.sync.ops import apply_op, board_lock
from vwkanban.sync.schemas import Op

log = logging.getLogger("vwkanban.sync")

router = APIRouter()

CLOSE_BAD_ORIGIN = 4400
CLOSE_NO_SESSION = 4401
CLOSE_NOT_MEMBER = 4403
CLOSE_BOARD_GONE = 4404
CLOSE_RATE = 4429
CLOSE_RECONNECT = 1012  # "service restart": the client comes back with its new cookie
CLOSE_PROTOCOL = 1008
CLOSE_UNSUPPORTED = 1003

HELLO_TIMEOUT_S = 10
OPS_PER_SECOND = 50
INBOX_MAX = 200
# Per user, over all their sockets: a tab sends at most 40 unanswered ops of 128 KB.
INBOX_MAX_CHARS = 8 * 1024 * 1024
# Further behind than this (events, or characters of them as sent), a client resyncs: a
# replay is queued at once and must fit the socket's outbox (hub.py), or the client would be
# closed, come back and be closed again.
REPLAY_MAX = 500
REPLAY_MAX_CHARS = 1 * 1024 * 1024
SOCKETS_PER_USER = 50
SESSION_CHECK_S = 30

_op_adapter: TypeAdapter[Op] = TypeAdapter(Op)


class Hello(BaseModel):
    model_config = ConfigDict(extra="forbid")
    t: str = Field(pattern="^hello$")
    client_id: uuid.UUID
    last_seq: int = Field(ge=0)


class _Bucket:
    """Token bucket: `rate` ops per second, bursts up to `rate`."""

    def __init__(self, rate: int) -> None:
        self.rate = rate
        self.tokens = float(rate)
        self.at = time.monotonic()

    def take(self) -> bool:
        now = time.monotonic()
        self.tokens = min(self.rate, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


def _first_error(e: ValidationError) -> str:
    err = e.errors()[0]
    field = ".".join(str(p) for p in err.get("loc", ()))
    msg = str(err.get("msg", "invalid")).removeprefix("Value error, ")
    return f"{field}: {msg}" if field else msg


async def _handshake(ws: WebSocket, raw_board_id: str) -> tuple[int, Membership | None, str]:
    """(close code or 0, membership, session hash)."""
    settings = ws.app.state.settings
    if not origin_allowed(ws.headers.get("origin"), settings.public_origin):
        return CLOSE_BAD_ORIGIN, None, ""
    token = ws.cookies.get(cookie_name(settings))
    async with ws.app.state.sessionmaker() as db:
        resolved = await resolve_session(db, token) if token else None
        if resolved is None:
            return CLOSE_NO_SESSION, None, ""
        user, _ = resolved
        try:
            board_id = uuid.UUID(raw_board_id)
        except ValueError:
            return CLOSE_BOARD_GONE, None, ""
        if await db.scalar(select(Board.id).where(Board.id == board_id)) is None:
            return CLOSE_BOARD_GONE, None, ""
        member = await load_membership(db, board_id, user)
        if member is None:
            return CLOSE_NOT_MEMBER, None, ""
        return 0, member, hash_token(token)


def _replay(events: Sequence[dict]) -> list[str] | None:
    """As they are sent, or None if that is too much: JSON writes a Cyrillic letter as six
    characters, so the size in the database says too little."""
    texts, size = [], 0
    for event in events:
        texts.append(dump({"t": "event", **event}))
        size += len(texts[-1])
        if size > REPLAY_MAX_CHARS:
            return None
    return texts


async def _welcome(ws: WebSocket, hub: Hub, conn: Conn, member: Membership, last_seq: int) -> int:
    """Registers `conn` and sends welcome + replay (or resync). Returns a close code if the
    board or the membership went away since the handshake, else 0."""
    board_id = conn.board_id
    async with board_lock(board_id):  # no op commits between the log read and registering
        async with ws.app.state.sessionmaker() as db:
            seq = await db.scalar(select(Board.seq).where(Board.id == board_id))
            if seq is None:
                return CLOSE_BOARD_GONE
            role = await member_role(db, board_id, member.user.id)
            if role is None:
                return CLOSE_NOT_MEMBER
            replay: list[str] | None = []
            if last_seq > seq or (last_seq and seq - last_seq > REPLAY_MAX):
                replay = None
            elif 0 < last_seq < seq:
                missed = (BoardEvent.board_id == board_id, BoardEvent.seq > last_seq)
                size = func.sum(func.length(cast(BoardEvent.payload, Text)))
                if (await db.scalar(select(size).where(*missed)) or 0) > REPLAY_MAX_CHARS:
                    replay = None
                else:
                    rows = (
                        await db.scalars(
                            select(BoardEvent.payload).where(*missed).order_by(BoardEvent.seq)
                        )
                    ).all()
                    replay = _replay(rows) if len(rows) == seq - last_seq else None  # trimmed
        new_user = hub.add(conn)
        conn.send(
            {
                "t": "welcome",
                "seq": seq,
                "user_id": str(member.user.id),
                "role": role,
                "presence": hub.presence(board_id),
                "cursors": hub.cursors(board_id, exclude=conn),
            }
        )
        if replay is None:
            conn.send({"t": "resync"})
        for event in replay or ():
            conn.send(event)
        if new_user:
            hub.announce(board_id, exclude=conn)
    return 0


async def _handle(ws: WebSocket, hub: Hub, conn: Conn, member: Membership, raw: str) -> None:
    try:
        msg = json.loads(raw)
    except (ValueError, RecursionError):  # RecursionError: nested too deep
        return conn.close(CLOSE_UNSUPPORTED)
    t = msg.get("t") if isinstance(msg, dict) else None
    if t == "ping":
        return conn.send({"t": "pong"})
    if t == "cursor":
        return _cursor(hub, conn, msg.get("card_id"))
    if t != "op":
        return conn.close(CLOSE_PROTOCOL)
    body = {k: v for k, v in msg.items() if k != "t"}
    try:
        op = _op_adapter.validate_python(body)
    except ValidationError as e:
        try:
            op_id = str(uuid.UUID(str(body.get("op_id"))))
        except ValueError:
            return conn.close(CLOSE_PROTOCOL)
        return conn.send(
            {
                "t": "reject",
                "op_id": op_id,
                "code": "validation",
                "message": _first_error(e),
                "current": None,
            }
        )
    async with ws.app.state.sessionmaker() as db:
        try:
            ack = await apply_op(db, member, conn.client_id, op, hub)
        except ApiError as e:
            conn.send(
                {
                    "t": "reject",
                    "op_id": str(op.op_id),
                    "code": e.code,
                    "message": e.detail,
                    "current": e.extra.get("current"),
                }
            )
        except DBAPIError as e:
            # Without an answer the client would keep the op and send it again forever.
            if not is_bad_value(e):
                raise
            conn.send(
                {
                    "t": "reject",
                    "op_id": str(op.op_id),
                    "code": "validation",
                    "message": BAD_VALUE,
                    "current": None,
                }
            )
        else:
            conn.send({"t": "ack", "op_id": str(op.op_id), "seq": ack.seq})


def _cursor(hub: Hub, conn: Conn, card_id: object) -> None:
    """No DB check: other clients show it only on a card they have."""
    if card_id is None:
        return hub.point(conn, None)
    try:
        hub.point(conn, uuid.UUID(str(card_id)))
    except ValueError:
        conn.close(CLOSE_PROTOCOL)


class _Inbox(asyncio.Queue[str | None]):
    """The messages waiting for the handler (None: the peer is gone). Their size counts
    towards the user's in `used`."""

    def __init__(self, maxsize: int, used: Counter[uuid.UUID], user_id: uuid.UUID) -> None:
        super().__init__(maxsize)
        self._used = used
        self._user_id = user_id

    def fits(self, text: str) -> bool:
        return self.qsize() < INBOX_MAX and self._used[self._user_id] + len(text) <= INBOX_MAX_CHARS

    def _put(self, item: str | None) -> None:
        self._used[self._user_id] += len(item or "")
        super()._put(item)

    def _get(self) -> str | None:
        item = super()._get()
        self._used[self._user_id] -= len(item or "")
        if not self._used[self._user_id]:
            del self._used[self._user_id]
        return item

    def drop(self) -> None:
        while not self.empty():
            self.get_nowait()


async def _read(ws: WebSocket, conn: Conn, inbox: _Inbox) -> None:
    """Receives until the peer goes away; enforces the op rate as messages arrive."""
    bucket = _Bucket(OPS_PER_SECOND)
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            text = message.get("text")
            if text is None:
                conn.close(CLOSE_UNSUPPORTED)
                continue
            if conn.closed:
                continue  # closing: drain until the peer's close arrives
            if not inbox.fits(text) or not bucket.take():
                conn.close(CLOSE_RATE)
                continue
            inbox.put_nowait(text)
    except (WebSocketDisconnect, RuntimeError):
        return
    finally:
        inbox.put_nowait(None)


@router.websocket("/api/boards/{board_id}/ws")
async def board_ws(ws: WebSocket, board_id: str) -> None:
    hub: Hub = ws.app.state.hub
    code, member, session = await _handshake(ws, board_id)
    await ws.accept()
    if code or member is None:
        await ws.close(code)
        return
    try:
        async with asyncio.timeout(HELLO_TIMEOUT_S):
            hello = Hello.model_validate_json(await ws.receive_text())
    except (TimeoutError, ValidationError, KeyError):
        await ws.close(CLOSE_PROTOCOL)
        return
    except (WebSocketDisconnect, RuntimeError):
        return

    if hub.count_user(member.user.id) >= SOCKETS_PER_USER:
        await ws.close(CLOSE_RATE)
        return
    conn = Conn(ws, member.board.id, member.user.id, member.user.username, session, hello.client_id)
    inbox = _Inbox(INBOX_MAX + 1, hub.inbound, member.user.id)
    reader: asyncio.Task | None = None
    try:
        if code := await _welcome(ws, hub, conn, member, hello.last_seq):
            conn.close(code)
            return
        reader = asyncio.create_task(_read(ws, conn, inbox))
        while (raw := await inbox.get()) is not None:
            if not conn.closed:
                await _handle(ws, hub, conn, member, raw)
    finally:
        hub.leave(conn)
        if reader is not None:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
        inbox.drop()
        await conn.stop()


async def close_dead_sessions(hub: Hub, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Closes the sockets whose session was deleted or has expired. Takes no board lock."""
    open_sessions = hub.sessions()
    if not open_sessions:
        return
    async with sessionmaker() as db:
        live = await live_sessions(db, open_sessions)
    for session in open_sessions - live:
        hub.close_session(session, CLOSE_NO_SESSION)


async def watch_sessions(hub: Hub, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Runs `close_dead_sessions` every SESSION_CHECK_S until cancelled."""
    while True:
        await asyncio.sleep(SESSION_CHECK_S)
        try:
            await close_dead_sessions(hub, sessionmaker)
        except Exception:  # e.g. the DB is restarting: the next round tries again
            log.exception("session check failed")
