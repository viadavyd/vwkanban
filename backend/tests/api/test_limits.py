"""What a stranger can make the app read or parse: body limits and hostile JSON."""

import asyncio

import httpx
import pytest

from tests.api.helpers import add_board, add_user
from tests.api.ops_helpers import PW, create, login_as, send
from tests.api.test_mcp import call, rpc
from vwkanban.boards import members, routes
from vwkanban.ids import uuid7
from vwkanban.limit import RateLimit, big_read
from vwkanban.main import MAX_BODY_BYTES
from vwkanban.mcp import server
from vwkanban.sync import ops

BIG = b"[" + b"[]," * (MAX_BODY_BYTES // 3) + b"[]]"


async def _chunks(body: bytes):
    for i in range(0, len(body), 65536):
        yield body[i : i + 65536]


@pytest.mark.parametrize("path", ["/api/boards", "/api/auth/login", "/api/auth/tokens"])
@pytest.mark.parametrize("chunked", [False, True])
async def test_a_big_body_is_refused_before_it_is_parsed(client, path, chunked):
    r = await client.post(
        path,
        content=_chunks(BIG) if chunked else BIG,
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413  # (nginx, in front, has the same cap and our error envelope)


async def _mcp(app, body: bytes, token: str) -> tuple[int, int]:
    """(status, how many times the app asked for the body), over raw ASGI."""
    reads, status = 0, 0

    async def receive():
        nonlocal reads
        reads += 1
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]

    headers = [(b"host", b"vwk.test"), (b"authorization", f"Bearer {token}".encode())]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/mcp",
        "raw_path": b"/api/mcp",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 1),
        "server": ("vwk.test", 80),
    }
    await app(scope, receive, send)
    return status, reads


async def test_mcp_checks_the_token_before_reading_the_body(client):
    assert await _mcp(client.app, b"{}", "vwk_not-a-token") == (401, 0)
    assert await _mcp(client.app, b"{}", "x") == (401, 0)


@pytest.mark.parametrize(
    "body",
    [
        b"[" * 100_000,
        b'{"jsonrpc":"2.0","method":"ping","id":NaN}',
        b'{"jsonrpc":"2.0","method":"ping","id":"\\ud800"}',
        b'{"jsonrpc":"2.0","method":"ping","id":{"a":1}}',
        b'{"jsonrpc":"2.0","method":"\\ud800","id":1}',
        b'{"jsonrpc":"2.0","method":5,"id":1}',
    ],
)
async def test_mcp_answers_hostile_json_with_400(mcp_agent, body):
    r = await mcp_agent.post("/api/mcp", content=body)
    assert r.status_code == 400, r.text
    assert (await rpc(mcp_agent, "ping")).status_code == 200


@pytest.mark.parametrize("path", ["/api/mcp/", "/api/auth/login/"])
async def test_a_trailing_slash_is_never_a_redirect(client, path):
    r = await client.post(path, json={})
    assert r.status_code == 404
    assert "location" not in r.headers


async def test_the_api_schema_is_not_served(client: httpx.AsyncClient):
    assert (await client.get("/openapi.json")).status_code == 404


# --- what a logged-in user can pile up -------------------------------------------------


@pytest.fixture
async def alice(engine, client):
    uid = await add_user(engine, "alice", PW)
    board, statuses = await add_board(engine, uid, "Shared")
    await login_as(client, "alice")
    return client, board, statuses


async def _import(c, board, body: bytes, **params):
    url = f"/api/boards/{board}/import"
    return await c.post(url, content=body, params=params, headers={"Content-Type": "text/csv"})


def _refused(r, words: str) -> None:
    assert r.status_code == 422, r.text
    assert words in r.json()["error"]["message"]


async def test_boards_members_columns_and_cards_are_limited(alice, engine, monkeypatch):
    c, board, (todo, *_) = alice
    monkeypatch.setattr(routes, "MAX_BOARDS", 2)
    monkeypatch.setattr(members, "MAX_MEMBERS", 2)
    monkeypatch.setattr(ops, "MAX_STATUSES", 4)
    monkeypatch.setattr(ops, "MAX_CARDS", 3)
    for name in ("bob", "carol"):
        await add_user(engine, name, PW)

    assert (await c.post("/api/boards", json={"title": "2"})).status_code == 201
    _refused(await c.post("/api/boards", json={"title": "3"}), "at most 2 boards")

    url = f"/api/boards/{board}/members"
    assert (await c.post(url, json={"username": "bob"})).status_code == 201
    _refused(await c.post(url, json={"username": "carol"}), "at most 2 members")

    _refused(await _import(c, board, b"title,status\na,X\nb,Y\n"), "at most 4 columns")
    column = {"id": uuid7(), "name": "X", "color": "red"}
    assert (await send(c, board, "status.create", column)).status_code == 200
    column = {"id": uuid7(), "name": "Y", "color": "red"}
    _refused(await send(c, board, "status.create", column), "at most 4 columns")

    parent = await create(c, board, todo)
    _refused(await _import(c, board, b"title\na\nb\nc\n"), "at most 3 cards")
    assert (await _import(c, board, b"title\na\nb\n")).status_code == 200
    data = {"id": uuid7(), "title": "x"}
    _refused(await send(c, board, "card.create", {**data, "status_id": todo}), "at most 3 cards")
    _refused(
        await send(c, board, "card.create", {**data, "parent_id": parent["id"]}), "at most 3 cards"
    )


async def test_requests_are_limited_per_user(alice, engine, make_client):
    c, board, (todo, *_) = alice
    c.app.state.op_limit = RateLimit(rate=0.0001, burst=1)
    await create(c, board, todo)
    r = await send(c, board, "card.create", {"id": uuid7(), "status_id": todo, "title": "x"})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"

    calls = (
        lambda: c.post("/api/boards", json={"title": "x"}),
        lambda: c.post("/api/auth/tokens", json={"name": "x", "password": PW}),
        lambda: c.post(f"/api/boards/{board}/members", json={"username": "guess"}),
        lambda: _import(c, board, b"title\nx\n", dry_run=1),
    )
    for request in calls:
        c.app.state.create_limit = RateLimit(rate=0.0001, burst=1)
        assert (await request()).status_code < 429
        assert (await request()).status_code == 429


async def test_a_boards_text_is_limited(alice, monkeypatch):
    """Whatever adds it: a create, a longer description, a restore or an import."""
    c, board, (todo, *_) = alice
    monkeypatch.setattr(ops, "MAX_BOARD_TEXT", 4096)
    words = "at most 4 KB"
    data = {"id": uuid7(), "title": "x", "status_id": todo, "description": "я" * 2100}  # bytes
    _refused(await send(c, board, "card.create", data), words)
    card = await create(c, board, todo)
    url = f"/api/boards/{board}"
    seq = (await c.get(url)).json()["seq"]

    async def describe(n: int):
        data = {"id": card["id"], "fields": {"description": "d" * n}}
        return await send(c, board, "card.update", data, base_seq=seq + 100)

    _refused(await describe(5000), words)
    assert (await c.get(url)).json()["seq"] == seq  # rolled back
    assert (await describe(3000)).status_code == 200
    _refused(await _import(c, board, b"title,description\na," + b"d" * 3000 + b"\n"), words)

    # Deleted text doesn't count, so it is counted again when it comes back.
    assert (await send(c, board, "card.delete", {"id": card["id"]})).status_code == 200
    data = {"id": uuid7(), "title": "x", "status_id": todo, "description": "d" * 3000}
    assert (await send(c, board, "card.create", data)).status_code == 200
    r = await send(c, board, "card.restore", {"id": card["id"]}, undo=True, base_seq=10**6)
    _refused(r, words)

    # A board that is over the limit already can still be read and made smaller.
    monkeypatch.setattr(ops, "MAX_BOARD_TEXT", 1024)
    data = {"id": data["id"], "fields": {"description": "short"}}
    assert (await send(c, board, "card.update", data, base_seq=seq + 100)).status_code == 200


async def test_restoring_cannot_pass_the_card_limit(alice, monkeypatch):
    c, board, (todo, *_) = alice
    monkeypatch.setattr(ops, "MAX_CARDS", 1)
    first = await create(c, board, todo)
    assert (await send(c, board, "card.delete", {"id": first["id"]})).status_code == 200
    await create(c, board, todo)
    r = await send(c, board, "card.restore", {"id": first["id"]}, undo=True, base_seq=10**6)
    _refused(r, "at most 1 cards")


async def test_big_reads_run_in_turn_and_hold_no_connection(alice):
    """The whole answer goes out before the next board is loaded; waiting holds no DB
    connection, so other requests still get one."""
    c, board, (todo, *_) = alice
    await create(c, board, todo, "x" * 300)
    url = f"/api/boards/{board}"
    async with big_read:
        waiting = [
            asyncio.create_task(c.get(u)) for u in (url, f"{url}/export.csv") for _ in range(15)
        ]
        await asyncio.sleep(0.3)
        assert not any(t.done() for t in waiting)
        assert (await asyncio.wait_for(c.get("/api/boards"), 3)).status_code == 200
    for r in await asyncio.gather(*waiting):
        assert r.status_code == 200
        assert int(r.headers["content-length"]) == len(r.content)
    assert not big_read.locked()
    assert (await c.get(f"/api/boards/{uuid7()}")).status_code == 404
    assert not big_read.locked()


async def test_a_huge_mcp_answer_is_refused(mcp_agent, monkeypatch):
    assert (await call(mcp_agent, "list_boards"))[0] is False
    monkeypatch.setattr(server, "MAX_RESULT", 5)
    is_error, message = await call(mcp_agent, "list_boards")
    assert is_error and "too big" in message
