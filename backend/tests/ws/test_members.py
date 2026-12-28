"""Removing a member disconnects them (plan §3.1, M4 accept)."""

import asyncio

from tests.api.test_cli import vwk
from tests.ws.test_ws import new_card


async def test_removed_member_is_disconnected_and_refused(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    b = await ws.connect(bob, board)
    b2 = await ws.connect(bob, board)  # every tab of bob's goes
    await a.expect("presence")

    r = await alice.http.delete(f"/api/boards/{board}/members/{bob.id}")
    assert r.status_code == 204
    assert await b.closed() == 4403
    assert await b2.closed() == 4403
    left = await a.expect("presence", lambda m: [u["username"] for u in m["users"]] == ["alice"])
    assert left

    again = await ws.raw(board, bob.cookie)
    await again.wait_closed()
    assert again.close_code == 4403

    # alice's socket is unaffected.
    op = await a.op("card.create", new_card(todo))
    assert (await a.answer(op))["t"] == "ack"


async def test_user_removed_by_the_cli_cant_write_or_reconnect(ws, database_url):
    """The CLI is another process: it can't close alice's open socket, but nothing she
    sends on it is applied, and bob, the new owner, goes on working."""
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    b = await ws.connect(bob, board)

    r = vwk(database_url, "user", "remove", "alice")
    assert r.returncode == 0, r.stderr

    op = await a.op("card.create", new_card(todo))
    rejected = await a.answer(op)
    assert (rejected["t"], rejected["code"]) == ("reject", "forbidden")
    again = await ws.raw(board, alice.cookie)
    await again.wait_closed()
    assert again.close_code == 4401

    op = await b.op("card.create", new_card(todo))
    assert (await b.answer(op))["t"] == "ack"
    assert [c["id"] for c in (await ws.board_state(bob, board))["cards"]]
    assert (await bob.http.get("/api/boards")).json()[0]["role"] == "owner"


async def test_demotion_and_promotion_reach_open_sockets(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    b = await ws.connect(bob, board, welcome=False)
    assert (await b.expect("welcome"))["role"] == "editor"
    b2 = await ws.connect(bob, board)  # every tab of bob's learns it
    url = f"/api/boards/{board}/members/{bob.id}"

    assert (await alice.http.patch(url, json={"role": "viewer"})).status_code == 200
    assert (await b.expect("role"))["role"] == "viewer"
    assert (await b2.expect("role"))["role"] == "viewer"
    op = await b.op("card.create", new_card(todo))
    refused = await b.answer(op)
    assert (refused["t"], refused["code"]) == ("reject", "forbidden")
    assert refused["message"] == "you can only view this board"

    # A viewer still follows the board live, and a new socket starts as one.
    op = await a.op("card.create", new_card(todo))
    assert (await a.answer(op))["t"] == "ack"
    assert (await b.event_for(op))["kind"] == "card.create"
    b3 = await ws.connect(bob, board, welcome=False)
    assert (await b3.expect("welcome"))["role"] == "viewer"

    assert (await alice.http.patch(url, json={"role": "editor"})).status_code == 200
    assert (await b.expect("role"))["role"] == "editor"
    op = await b.op("card.create", new_card(todo))
    assert (await b.answer(op))["t"] == "ack"
    assert (await a.event_for(op))["actor"]["username"] == "bob"
    assert not [m for m in a.messages if m["t"] == "role"]  # only bob's sockets got it
    assert len((await ws.board_state(alice, board))["cards"]) == 2


async def test_a_socket_joining_during_a_role_change_ends_up_with_the_new_role(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, _ = await ws.board(alice, bob)
    url = f"/api/boards/{board}/members/{bob.id}"
    for role in ("viewer", "editor") * 5:
        b, r = await asyncio.gather(
            ws.connect(bob, board), alice.http.patch(url, json={"role": role})
        )
        assert r.status_code == 200
        await b.send({"t": "ping"})
        await b.expect("pong")  # whatever the change sent is here by now
        told = [m["role"] for m in b.messages if m["t"] in ("welcome", "role")]
        assert told[-1] == role
        await b.close()


async def test_a_socket_joining_during_its_users_removal_is_closed(ws, engine):
    """It used to stay on the board, and get every change, if it joined at the right moment."""
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, _ = await ws.board(alice, bob)
    url = f"/api/boards/{board}/members"
    for _ in range(15):
        socks = asyncio.gather(*(ws.connect(bob, board, welcome=False) for _ in range(4)))
        r = await alice.http.delete(f"{url}/{bob.id}")
        assert r.status_code == 204
        for b in await socks:
            assert await b.closed() == 4403
        r = await alice.http.post(url, json={"username": "bob"})
        assert r.status_code == 201
