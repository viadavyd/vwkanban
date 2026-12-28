"""Changing your password ends your sessions, live sockets included; this
browser gets a new one (plan §3.1)."""

from dataclasses import replace

from tests.api.ops_helpers import PW
from tests.ws.test_ws import new_card


async def test_password_change_ends_every_session_but_not_other_users(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    async with ws.server.client() as other:
        r = await other.post("/api/auth/login", json={"username": "alice", "password": PW})
        assert r.status_code == 200
        laptop = replace(alice, cookie=other.cookies["vwk_session"], http=other)

        here = await ws.connect(alice, board)
        here2 = await ws.connect(alice, board)  # another tab of the same browser
        there = await ws.connect(laptop, board)
        b = await ws.connect(bob, board)

        r = await alice.http.post(
            "/api/auth/password", json={"current_password": PW, "new_password": "n3w-s3cret"}
        )
        assert r.status_code == 204, r.text
        assert await there.closed() == 4401
        again = await ws.raw(board, laptop.cookie)
        await again.wait_closed()
        assert again.close_code == 4401

    # This browser's tabs come back with the session the change gave them.
    assert await here.closed() == 1012
    assert await here2.closed() == 1012
    stale = await ws.raw(board, alice.cookie)
    await stale.wait_closed()
    assert stale.close_code == 4401
    alice = replace(alice, cookie=alice.http.cookies["vwk_session"])
    here = await ws.connect(alice, board)
    op = await here.op("card.create", new_card(todo))
    assert (await here.answer(op))["t"] == "ack"
    await b.event_for(op)  # and the other user never noticed
