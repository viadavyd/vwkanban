"""What a stranger can make the app read or parse: body limits and hostile JSON."""

import httpx
import pytest

from tests.api.helpers import add_board, add_user
from tests.api.ops_helpers import PW, create, login_as, send
from tests.api.test_mcp import rpc
from vwkanban.boards import members, routes
from vwkanban.ids import uuid7
from vwkanban.limit import RateLimit
from vwkanban.main import MAX_BODY_BYTES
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
        lambda: c.post("/api/auth/tokens", json={"name": "x"}),
        lambda: c.post(f"/api/boards/{board}/members", json={"username": "guess"}),
        lambda: _import(c, board, b"title\nx\n", dry_run=1),
    )
    for request in calls:
        c.app.state.create_limit = RateLimit(rate=0.0001, burst=1)
        assert (await request()).status_code < 429
        assert (await request()).status_code == 429
