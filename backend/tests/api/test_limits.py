"""What a stranger can make the app read or parse: body limits and hostile JSON."""

import httpx
import pytest

from tests.api.test_mcp import rpc
from vwkanban.main import MAX_BODY_BYTES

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
