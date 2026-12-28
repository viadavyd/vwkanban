"""Values Postgres can't store are the client's mistake: never a 500, never a stuck op."""

import pytest

from tests.api.helpers import add_board, add_user
from tests.api.ops_helpers import PW, create, login_as, send
from tests.api.test_mcp import call
from vwkanban.ids import uuid7
from vwkanban.sync import ops


@pytest.fixture
async def alice(engine, client):
    uid = await add_user(engine, "alice", PW)
    board, statuses = await add_board(engine, uid, "Shared")
    await login_as(client, "alice")
    return client, board, statuses


async def test_nul_characters_are_422(alice):
    c, board, (todo, *_) = alice
    assert (await c.post("/api/boards", json={"title": "a\0b"})).status_code == 422
    assert (
        await c.post("/api/auth/tokens", json={"name": "a\0b", "password": PW})
    ).status_code == 422
    r = await c.post("/api/auth/login", json={"username": "a\0b", "password": PW})
    assert r.status_code == 422
    r = await send(c, board, "card.create", {"id": uuid7(), "status_id": todo, "title": "a\0b"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"
    r = await c.post(
        f"/api/boards/{board}/import",
        content=b"title,description\nx,a\0b\n",
        headers={"Content-Type": "text/csv"},
    )
    assert r.status_code == 422
    assert (await c.get(f"/api/boards/{board}")).json()["seq"] == 0  # nothing was written


async def test_mcp_tools_name_the_bad_value(mcp_agent, engine):
    is_error, board = await call(mcp_agent, "list_boards")
    assert not is_error
    async with engine.connect() as conn:
        uid = (await conn.exec_driver_sql("SELECT id FROM users")).scalar_one()
    board, _ = await add_board(engine, uid, "Mine")
    for tool, args in (
        ("get_card", {"number": 10**12}),
        ("create_card", {"title": "a\0b"}),
    ):
        is_error, text = await call(mcp_agent, tool, board_id=str(board), **args)
        assert is_error and "can't be stored" in text


async def test_tags_are_limited_when_creating_too(alice):
    c, board, (todo, *_) = alice
    tags = [f"t{i}" for i in range(51)]
    data = {"id": uuid7(), "status_id": todo, "title": "x"}
    assert (await send(c, board, "card.create", {**data, "tags": tags})).status_code == 422
    kid = {"id": str(uuid7()), "title": "kid", "tags": tags}
    assert (await send(c, board, "card.create", {**data, "children": [kid]})).status_code == 422
    assert (await send(c, board, "card.create", {**data, "tags": tags[:50]})).status_code == 200


async def test_a_spot_with_an_endless_key_is_refused(alice, monkeypatch):
    c, board, (todo, *_) = alice
    monkeypatch.setattr(ops, "KEY_MAX", 2)
    a = await create(c, board, todo)
    await create(c, board, todo, after=a["id"])
    data = {"id": uuid7(), "status_id": todo, "title": "x", "after_id": a["id"]}
    r = await send(c, board, "card.create", data)
    assert r.status_code == 422
    assert "one spot" in r.json()["error"]["message"]
