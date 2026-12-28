"""An agent's MCP writes reach open boards live, like another tab's ops (design §3.8)."""

import json

import httpx

from tests.api.ops_helpers import PW


async def test_agent_writes_reach_open_sockets(ab):
    ws, alice, bob, board, (todo, doing, _), a, b = ab
    r = await alice.http.post("/api/auth/tokens", json={"name": "agent", "password": PW})
    token = r.json()
    async with httpx.AsyncClient(
        base_url=ws.server.base, headers={"Authorization": f"Bearer {token['token']}"}
    ) as agent:

        async def call(tool: str, **args) -> dict:
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
            msg["params"] = {"name": tool, "arguments": {"board_id": str(board), **args}}
            result = (await agent.post("/api/mcp", json=msg)).json()["result"]
            assert not result["isError"], result
            return json.loads(result["content"][0]["text"])

        card = await call("create_card", title="From the agent")
        for sock in (a, b):
            ev = await sock.expect("event", lambda m: m["kind"] == "card.create")
            assert ev["data"]["card"]["title"] == "From the agent"
            assert ev["actor"]["username"] == "alice"
            assert ev["client_id"] == token["id"]

        await call("move_card", number=card["number"], column="Doing")
        for sock in (a, b):
            ev = await sock.expect("event", lambda m: m["kind"] == "card.move")
            assert ev["data"]["card"]["status_id"] == str(doing)

    # Bob's text edit after the agent's is not refused: the agent is just another client.
    oid = await b.op(
        "card.update",
        {"id": card_id(ev), "fields": {"title": "Bob's"}},
        base_seq=ev["seq"],
    )
    assert (await b.answer(oid))["t"] == "ack"


def card_id(ev: dict) -> str:
    return ev["data"]["card"]["id"]
