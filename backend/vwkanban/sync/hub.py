"""In-memory fan-out per board (plan §1: one worker, so one process holds every socket).

Each socket gets an outbound queue drained by its own writer task, so `broadcast` never
awaits: `apply_op` calls it under the board lock, and a slow client can't stall the board.
A client that falls `OUTBOX_MAX` messages (or `OUTBOX_MAX_CHARS`) behind is closed (it
reconnects and catches up by replay or resync).
"""

import asyncio
import contextlib
import json
import uuid
from collections import Counter, defaultdict
from typing import Any

from fastapi import WebSocket

OUTBOX_MAX = 1000
OUTBOX_MAX_CHARS = 4 * 1024 * 1024
CLOSE_TOO_SLOW = 1013  # "try again later"

_CLOSE = object()


def dump(msg: dict) -> str:
    return json.dumps(msg, default=str)


class Conn:
    """One accepted board socket."""

    def __init__(
        self,
        ws: WebSocket,
        board_id: uuid.UUID,
        user_id: uuid.UUID,
        username: str,
        session: str,
        client_id: uuid.UUID,
    ) -> None:
        self.ws = ws
        self.board_id = board_id
        self.user_id = user_id
        self.username = username
        self.session = session  # sha256 of the session cookie (sessions.id)
        self.client_id = client_id
        self.card_id: uuid.UUID | None = None  # the card this tab has selected (cursor)
        self.closed = False
        self.close_code = 1000
        self._queue: asyncio.Queue[Any] = asyncio.Queue()  # JSON texts, or _CLOSE
        self._queued = 0  # characters in it
        self._writer = asyncio.create_task(self._write())

    def send(self, msg: dict | str) -> None:
        """`msg` is a message, or its JSON (a broadcast is serialized once for everyone)."""
        if self.closed:
            return
        text = msg if isinstance(msg, str) else dump(msg)
        if self._queue.qsize() >= OUTBOX_MAX or self._queued + len(text) > OUTBOX_MAX_CHARS:
            self.close(CLOSE_TOO_SLOW, drop_pending=True)
            return
        self._queued += len(text)
        self._queue.put_nowait(text)

    def close(self, code: int, *, drop_pending: bool = False) -> None:
        """Closes after the queued messages are sent (or at once with `drop_pending`)."""
        if self.closed:
            return
        self.closed = True
        self.close_code = code
        if drop_pending:
            while not self._queue.empty():
                self._queue.get_nowait()
        self._queue.put_nowait(_CLOSE)

    async def _write(self) -> None:
        try:
            while True:
                msg = await self._queue.get()
                if msg is _CLOSE:
                    await self.ws.close(self.close_code)
                    return
                await self.ws.send_text(msg)
                self._queued -= len(msg)
        except Exception:
            # The peer went away mid-send (the error type depends on the ASGI server);
            # the handler's receive loop sees the disconnect and cleans up.
            return

    async def stop(self) -> None:
        """Ends the writer once the handler is done (lets a pending close frame go out)."""
        if not self._writer.done() and not self.closed:
            self._writer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._writer


class Hub:
    def __init__(self) -> None:
        self._boards: defaultdict[uuid.UUID, set[Conn]] = defaultdict(set)
        # Characters each user has sent that wait to be handled, over all their sockets.
        self.inbound: Counter[uuid.UUID] = Counter()

    def conns(self, board_id: uuid.UUID) -> list[Conn]:
        return list(self._boards.get(board_id, ()))

    def presence(self, board_id: uuid.UUID) -> list[dict]:
        """Users on the board, one entry per user however many tabs they have open."""
        users = {c.user_id: c.username for c in self._boards.get(board_id, ())}
        return [
            {"user_id": str(uid), "username": name}
            for uid, name in sorted(users.items(), key=lambda u: u[1])
        ]

    def cursors(self, board_id: uuid.UUID, exclude: Conn | None = None) -> list[dict]:
        """The selected card of every other tab on the board that has one."""
        return [
            _cursor(c) for c in self.conns(board_id) if c is not exclude and c.card_id is not None
        ]

    def point(self, conn: Conn, card_id: uuid.UUID | None) -> None:
        """`conn` selected `card_id` (None: nothing): tells the board's other sockets."""
        if card_id == conn.card_id:
            return
        conn.card_id = card_id
        msg = dump({"t": "cursor", **_cursor(conn)})
        for c in self.conns(conn.board_id):
            if c is not conn:
                c.send(msg)

    def add(self, conn: Conn) -> bool:
        """Registers `conn`; True if that brought a new user onto the board."""
        conns = self._boards[conn.board_id]
        new_user = all(c.user_id != conn.user_id for c in conns)
        conns.add(conn)
        return new_user

    def announce(self, board_id: uuid.UUID, exclude: Conn | None = None) -> None:
        msg = dump({"t": "presence", "users": self.presence(board_id)})
        for c in self.conns(board_id):
            if c is not exclude:
                c.send(msg)

    def leave(self, conn: Conn) -> None:
        conns = self._boards.get(conn.board_id)
        if conns is None or conn not in conns:
            return
        self.point(conn, None)
        conns.discard(conn)
        if not conns:
            del self._boards[conn.board_id]
        elif all(c.user_id != conn.user_id for c in conns):
            self.announce(conn.board_id)

    def broadcast(self, board_id: uuid.UUID, msg: dict) -> None:
        text = dump(msg)
        for c in self.conns(board_id):
            c.send(text)

    def count_user(self, user_id: uuid.UUID) -> int:
        """How many sockets the user has open, on every board."""
        return sum(c.user_id == user_id for conns in self._boards.values() for c in conns)

    def send_user(self, board_id: uuid.UUID, user_id: uuid.UUID, msg: dict) -> None:
        """To every socket `user_id` has open on the board."""
        for c in self.conns(board_id):
            if c.user_id == user_id:
                c.send(msg)

    def _close(self, conns: list[Conn], code: int) -> None:
        for c in conns:
            self.leave(c)
            c.close(code)

    def close_board(self, board_id: uuid.UUID, code: int) -> None:
        self._close(self.conns(board_id), code)

    def close_user(self, board_id: uuid.UUID, user_id: uuid.UUID, code: int) -> None:
        self._close([c for c in self.conns(board_id) if c.user_id == user_id], code)

    def sessions(self) -> set[str]:
        """The distinct sessions behind every open socket."""
        return {c.session for conns in self._boards.values() for c in conns}

    def close_session(self, session: str, code: int) -> None:
        self._close(
            [c for conns in self._boards.values() for c in conns if c.session == session], code
        )


def _cursor(conn: Conn) -> dict:
    return {
        "client_id": str(conn.client_id),
        "user_id": str(conn.user_id),
        "username": conn.username,
        "card_id": None if conn.card_id is None else str(conn.card_id),
    }
