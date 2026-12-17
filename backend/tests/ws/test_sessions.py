"""Open sockets lose a session that was revoked outside the app (`vwk user passwd`) or
expired (design §3.2). The app runs in this process, so the tests reach its hub and call
the check directly instead of waiting for its interval."""

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastapi import FastAPI
from sqlalchemy import text

from tests.conftest import make_settings
from tests.ws.conftest import WAIT_S, Harness, Server
from vwkanban.ids import uuid7
from vwkanban.main import create_app
from vwkanban.sync import ws as ws_module
from vwkanban.sync.hub import Hub
from vwkanban.sync.ws import close_dead_sessions, watch_sessions


@asynccontextmanager
async def running_app(database_url: str, engine) -> AsyncIterator[tuple[FastAPI, Harness]]:
    app = create_app(make_settings(database_url))
    with socket.create_server(("127.0.0.1", 0)) as sock:  # listening: early clients queue
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        h = Harness(Server(f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}"), engine)
        try:
            yield app, h
        finally:
            await h.aclose()
            server.should_exit = True
            async with asyncio.timeout(WAIT_S):
                await task


async def revoke(engine, user) -> None:
    """What `vwk user passwd` does to the sessions, from outside the app."""
    async with engine.begin() as db:
        await db.execute(text("DELETE FROM sessions WHERE user_id = :u"), {"u": user.id})


async def set_expiry(engine, user, interval: str):
    async with engine.begin() as db:
        return await db.scalar(
            text(
                "UPDATE sessions SET expires_at = now() + CAST(:i AS text)::interval"
                " WHERE user_id = :u RETURNING expires_at"
            ),
            {"i": interval, "u": user.id},
        )


@pytest.mark.parametrize("how", ["revoked", "expired"])
async def test_dead_session_closes_only_its_sockets(database_url, engine, how):
    async with running_app(database_url, engine) as (app, h):
        alice, bob = await h.user("alice"), await h.user("bob")
        board, (todo, *_) = await h.board(alice, bob)
        a1, a2 = await h.connect(alice, board), await h.connect(alice, board)
        b = await h.connect(bob, board)
        bob_expiry = await set_expiry(engine, bob, "1 hour")
        if how == "revoked":
            await revoke(engine, alice)
        else:
            await set_expiry(engine, alice, "-1 second")

        await close_dead_sessions(app.state.hub, app.state.sessionmaker)

        assert await a1.closed() == 4401
        assert await a2.closed() == 4401
        await b.expect("presence", lambda m: [u["username"] for u in m["users"]] == ["bob"])
        op = await b.op("card.create", {"id": uuid7(), "status_id": todo, "title": "still here"})
        await b.event_for(op)
        async with engine.connect() as db:  # the check must not slide a live session
            now = await db.scalar(
                text("SELECT expires_at FROM sessions WHERE user_id = :u"), {"u": bob.id}
            )
        assert now == bob_expiry


async def test_running_app_checks_by_itself(database_url, engine, monkeypatch):
    monkeypatch.setattr(ws_module, "SESSION_CHECK_S", 0.01)
    async with running_app(database_url, engine) as (_, h):
        alice = await h.user("alice")
        board, _ = await h.board(alice)
        a = await h.connect(alice, board)
        await revoke(engine, alice)
        assert await a.closed() == 4401


async def test_no_query_without_sockets():
    def no_db():
        raise AssertionError("queried the DB with no sockets open")

    await close_dead_sessions(Hub(), no_db)


async def test_watcher_survives_errors(monkeypatch, caplog):
    calls = 0
    again = asyncio.Event()

    async def check(hub, sessionmaker):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("db is down")
        again.set()

    monkeypatch.setattr(ws_module, "SESSION_CHECK_S", 0)
    monkeypatch.setattr(ws_module, "close_dead_sessions", check)
    task = asyncio.create_task(watch_sessions(Hub(), None))
    try:
        async with asyncio.timeout(WAIT_S):
            await again.wait()
    finally:
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "session check failed" in caplog.text
