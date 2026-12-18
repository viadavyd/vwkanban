"""Broadcasts board events written outside the app process (plan §3.6: `vwk board
import`). The writer sends `pg_notify(EVENTS_CHANNEL, {board_id, seq})` in its
transaction; Postgres delivers it on commit, and the app sends the logged event to the
board's sockets under the board lock, like its own. A missed notice (the app was
restarting) only delays clients until their next event or reconnect, which resyncs."""

import asyncio
import json
import logging
import uuid

import asyncpg
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from vwkanban.sync.hub import Hub
from vwkanban.sync.models import BoardEvent
from vwkanban.sync.ops import EVENTS_CHANNEL, board_lock

log = logging.getLogger(__name__)

RETRY_S = 5.0


async def broadcast_logged(
    hub: Hub, sessionmaker: async_sessionmaker[AsyncSession], board_id: uuid.UUID, seq: int
) -> None:
    if not hub.conns(board_id):
        return
    async with board_lock(board_id):
        async with sessionmaker() as db:
            payload = await db.scalar(
                select(BoardEvent.payload).where(
                    BoardEvent.board_id == board_id, BoardEvent.seq == seq
                )
            )
        if payload is not None:
            hub.broadcast(board_id, {"t": "event", **payload})


async def _listen_once(dsn: str, on_notice) -> None:
    """Returns when the connection is lost."""
    conn = await asyncpg.connect(dsn)
    lost = asyncio.Event()
    conn.add_termination_listener(lambda _conn: lost.set())
    try:
        await conn.add_listener(EVENTS_CHANNEL, on_notice)
        await lost.wait()
    finally:
        await conn.close()


async def listen_events(
    hub: Hub, sessionmaker: async_sessionmaker[AsyncSession], database_url: str
) -> None:
    """Listens on EVENTS_CHANNEL until cancelled, reconnecting after a lost connection."""
    dsn = make_url(database_url).set(drivername="postgresql").render_as_string(False)
    tasks: set[asyncio.Task] = set()

    def on_notice(_conn, _pid, _channel, raw: str) -> None:
        try:
            notice = json.loads(raw)
            board_id, seq = uuid.UUID(notice["board_id"]), int(notice["seq"])
        except (ValueError, KeyError, TypeError):
            log.warning("bad %s notice: %r", EVENTS_CHANNEL, raw)
            return
        task = asyncio.create_task(broadcast_logged(hub, sessionmaker, board_id, seq))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    while True:
        try:
            await _listen_once(dsn, on_notice)
        except asyncio.CancelledError:
            raise
        except Exception:  # e.g. the DB is restarting
            log.exception("listening for board events failed")
        await asyncio.sleep(RETRY_S)
