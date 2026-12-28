"""Personal tokens and the MCP endpoint (design §3.8)."""

import json

import pytest

from tests.api.helpers import add_board, add_member, add_user
from tests.api.ops_helpers import PW, create, login_as, send
from tests.api.test_cli import vwk
from vwkanban.limit import RateLimit
from vwkanban.mcp.server import PROTOCOL_VERSIONS


@pytest.fixture
async def setup(engine, make_client):
    alice = await add_user(engine, "alice", PW)
    bob = await add_user(engine, "bob", PW)
    board, statuses = await add_board(engine, alice, "Shared")
    async with make_client() as a, make_client(origin=None) as agent:
        await login_as(a, "alice")
        r = await a.post("/api/auth/tokens", json={"name": "laptop agent", "password": PW})
        assert r.status_code == 201, r.text
        agent.headers["Authorization"] = f"Bearer {r.json()['token']}"
        yield a, agent, board, statuses, alice, bob


async def rpc(agent, method: str, params: dict | None = None, *, req_id=1):
    msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    return await agent.post("/api/mcp", json=msg)


async def call(agent, tool: str, **args) -> tuple[bool, object]:
    """(is_error, the result: parsed JSON, or the error text)."""
    r = await rpc(agent, "tools/call", {"name": tool, "arguments": args})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    return result["isError"], (text if result["isError"] else json.loads(text))


async def ok(agent, tool: str, **args):
    is_error, out = await call(agent, tool, **args)
    assert not is_error, out
    return out


# --- tokens ----------------------------------------------------------------------------


async def test_tokens_are_listed_without_the_secret_and_revoked(setup):
    a, agent, *_ = setup
    tokens = (await a.get("/api/auth/tokens")).json()
    assert [t["name"] for t in tokens] == ["laptop agent"]
    assert "token" not in tokens[0] and tokens[0]["last_used_at"] is None

    assert (await rpc(agent, "ping")).status_code == 200
    assert (await a.get("/api/auth/tokens")).json()[0]["last_used_at"] is not None

    assert (await a.delete(f"/api/auth/tokens/{tokens[0]['id']}")).status_code == 204
    r = await rpc(agent, "ping")
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Bearer")
    assert (await a.delete(f"/api/auth/tokens/{tokens[0]['id']}")).status_code == 404


async def test_tokens_are_per_user_and_need_a_session(setup, make_client):
    a, agent, *_ = setup
    tid = (await a.get("/api/auth/tokens")).json()[0]["id"]
    async with make_client() as b:
        await login_as(b, "bob")
        assert (await b.get("/api/auth/tokens")).json() == []
        assert (await b.delete(f"/api/auth/tokens/{tid}")).status_code == 404
    # A token can't manage tokens: the cookie is the only way in.
    assert (await agent.get("/api/auth/tokens")).status_code == 401


async def test_token_name_is_validated(setup):
    a, *_ = setup
    r = await a.post("/api/auth/tokens", json={"name": "  ", "password": PW})
    assert r.status_code == 422


async def test_a_token_needs_the_password(setup):
    """So a stolen session can't be turned into access that outlives it."""
    a, *_ = setup
    url = "/api/auth/tokens"
    assert (await a.post(url, json={"name": "x"})).status_code == 422
    a.app.state.login_limit = RateLimit(rate=0.0001, burst=2)
    for _ in range(3):  # right ones don't count
        assert (await a.post(url, json={"name": "x", "password": PW})).status_code == 201
    codes = [
        (await a.post(url, json={"name": "x", "password": "nope-nope"})).status_code
        for _ in range(3)
    ]
    assert codes == [403, 403, 429]
    assert (await a.get("/api/auth/me")).status_code == 200  # still logged in
    assert len((await a.get(url)).json()) == 4


# --- protocol --------------------------------------------------------------------------


async def test_initialize_and_tools_list(setup):
    _, agent, *_ = setup
    r = await rpc(agent, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    body = r.json()
    assert body["id"] == 1
    assert body["result"]["protocolVersion"] == "2025-06-18"
    assert "tools" in body["result"]["capabilities"]
    r = await rpc(agent, "initialize", {"protocolVersion": "1999-01-01"})
    assert r.json()["result"]["protocolVersion"] == PROTOCOL_VERSIONS[0]

    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert (await agent.post("/api/mcp", json=note)).status_code == 202

    tools = (await rpc(agent, "tools/list")).json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names >= {"list_boards", "get_board", "create_card", "update_card", "move_card"}
    for t in tools:
        assert t["inputSchema"]["type"] == "object"


async def test_protocol_errors(setup):
    _, agent, *_ = setup
    assert (await rpc(agent, "nope")).json()["error"]["code"] == -32601
    r = await rpc(agent, "tools/call", {"name": "nope", "arguments": {}})
    assert r.json()["error"]["code"] == -32602
    r = await agent.post("/api/mcp", content=b"{not json", headers={"content-type": "x"})
    assert r.status_code == 400 and r.json()["error"]["code"] == -32700
    assert (await agent.get("/api/mcp")).status_code == 405


async def test_auth_and_origin(setup, make_client):
    _, agent, *_ = setup
    async with make_client(origin=None) as anon:
        assert (await rpc(anon, "ping")).status_code == 401
        anon.headers["Authorization"] = "Bearer vwk_wrong"
        assert (await rpc(anon, "ping")).status_code == 401
    # A browser page on another origin can't use a token (DNS rebinding).
    r = await agent.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Origin": "http://evil.example"},
    )
    assert r.status_code == 403


async def test_a_session_cookie_is_not_enough(setup):
    a, *_ = setup
    assert (await rpc(a, "ping")).status_code == 401


# --- tools -----------------------------------------------------------------------------


async def test_read_tools(setup, engine):
    a, agent, board, (todo, doing, _), alice, bob = setup
    first = await create(a, board, todo, "Write the spec")
    await create(a, board, doing, "Ship it")
    await send(
        a,
        board,
        "card.update",
        {"id": first["id"], "fields": {"description": "about pizza", "tags": ["docs"]}},
        base_seq=2,
    )

    boards = (await ok(agent, "list_boards"))["boards"]
    assert [(b["title"], b["role"], b["cards"]) for b in boards] == [("Shared", "owner", 2)]

    got = await ok(agent, "get_board", board_id=str(board))
    assert [c["name"] for c in got["columns"]] == ["Todo", "Doing", "Done"]
    assert got["columns"][0]["cards"][0]["number"] == first["number"]
    assert "description" not in got["columns"][0]["cards"][0]

    card = await ok(agent, "get_card", board_id=str(board), number=first["number"])
    assert card["description"] == "about pizza" and card["column"] == "Todo"

    found = (await ok(agent, "search_cards", board_id=str(board), query="PIZZA"))["cards"]
    assert [c["title"] for c in found] == ["Write the spec"]
    found = (await ok(agent, "search_cards", board_id=str(board), query="docs"))["cards"]
    assert len(found) == 1
    found = (await ok(agent, "search_cards", board_id=str(board), query="%"))["cards"]
    assert found == []


async def test_non_member_sees_no_board(setup, engine):
    _, agent, *_ = setup
    carol = await add_user(engine, "carol", PW)
    other, _ = await add_board(engine, carol, "Private")
    is_error, msg = await call(agent, "get_board", board_id=str(other))
    assert is_error and "not found" in msg
    assert len((await ok(agent, "list_boards"))["boards"]) == 1


async def test_write_tools_go_through_ops(setup):
    a, agent, board, (todo, doing, _), *_ = setup
    b = str(board)
    one = await ok(agent, "create_card", board_id=b, title="One", tags=["x"], date="2027-01-02")
    assert one["column"] == "Todo" and one["date"] == "2027-01-02"
    two = await ok(agent, "create_card", board_id=b, title="Two", position="top")
    child = await ok(agent, "create_card", board_id=b, title="Sub", parent=one["number"])
    assert child["parent"] == one["number"]

    col = (await ok(agent, "get_board", board_id=b))["columns"][0]["cards"]
    assert [c["title"] for c in col] == ["Two", "One"]
    assert col[1]["children"] == "0/1 done"

    upd = await ok(agent, "update_card", board_id=b, number=one["number"], is_done=True, date=None)
    assert upd["is_done"] and upd["date"] is None and upd["title"] == "One"

    moved = await ok(agent, "move_card", board_id=b, number=two["number"], column="doing")
    assert moved["column"] == "Doing"
    await ok(agent, "move_card", board_id=b, number=one["number"], column="Doing", position="top")
    col = (await ok(agent, "get_board", board_id=b))["columns"][1]["cards"]
    assert [c["title"] for c in col] == ["One", "Two"]
    await ok(agent, "move_card", board_id=b, number=one["number"], after=two["number"])
    col = (await ok(agent, "get_board", board_id=b))["columns"][1]["cards"]
    assert [c["title"] for c in col] == ["Two", "One"]

    assert await ok(agent, "delete_card", board_id=b, number=one["number"]) == {
        "deleted": one["number"]
    }
    is_error, msg = await call(agent, "get_card", board_id=b, number=child["number"])
    assert is_error  # children go with their parent

    # Every write is an op: logged under alice's name, visible to the browser.
    hist = (await a.get(f"/api/boards/{board}/history")).json()["events"]
    assert {e["actor"] for e in hist} == {"alice"}
    assert len(hist) == 8


async def test_tool_errors_are_results(setup):
    _, agent, board, *_ = setup
    b = str(board)
    is_error, msg = await call(agent, "create_card", board_id=b, title="x", column="Nope")
    assert is_error and "Todo, Doing, Done" in msg
    is_error, msg = await call(agent, "create_card", board_id=b, title="x", tags=["a;b"])
    assert is_error and "tags" in msg
    is_error, msg = await call(agent, "create_card", board_id=b)
    assert is_error and "title" in msg
    is_error, msg = await call(agent, "update_card", board_id=b, number=99, title="x")
    assert is_error and "#99" in msg


async def test_viewer_reads_but_cant_write(setup, engine, make_client):
    _, _, board, (todo, *_), alice, bob = setup
    await add_member(engine, board, bob, "viewer")
    async with make_client() as b, make_client(origin=None) as agent:
        await login_as(b, "bob")
        token = (await b.post("/api/auth/tokens", json={"name": "t", "password": PW})).json()[
            "token"
        ]
        agent.headers["Authorization"] = f"Bearer {token}"
        assert (await ok(agent, "get_board", board_id=str(board)))["your_role"] == "viewer"
        is_error, msg = await call(agent, "create_card", board_id=str(board), title="x")
        assert is_error and msg.startswith("forbidden")


async def test_removed_user_loses_their_tokens(setup, database_url, engine):
    _, agent, board, _, _, bob = setup
    await add_member(engine, board, bob, "editor")
    assert vwk(database_url, "user", "remove", "alice").returncode == 0
    assert (await rpc(agent, "ping")).status_code == 401


async def test_tool_calls_are_rate_limited_per_token(setup):
    a, agent, board, *_ = setup
    agent.app.state.mcp_limit = RateLimit(rate=0.001, burst=2)
    assert (await call(agent, "list_boards"))[0] is False
    assert (await call(agent, "list_boards"))[0] is False
    is_error, msg = await call(agent, "create_card", board_id=str(board), title="x")
    assert is_error and msg.startswith("rate_limited")
    assert (await rpc(agent, "ping")).status_code == 200  # only tool calls count
    # Nothing was written.
    assert (await a.get(f"/api/boards/{board}")).json()["cards"] == []
