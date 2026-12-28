"""The board WebSocket (plan §3.2): handshake, welcome and presence, fan-out, ack/reject,
replay and resync, closes on logout / board delete, rate and size limits."""

import asyncio
from collections import Counter

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import connect

from tests.api.ops_helpers import op_body
from vwkanban.ids import uuid7
from vwkanban.sync.models import trim_events
from vwkanban.sync.ws import INBOX_MAX, INBOX_MAX_CHARS, SOCKETS_PER_USER, _Inbox


def new_card(status, title="card", **extra) -> dict:
    return {"id": uuid7(), "status_id": status, "title": title, **extra}


# --- handshake ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case", "code"),
    [("no cookie", 4401), ("bad origin", 4400), ("no origin", 4400), ("stranger", 4403)],
)
async def test_handshake_rejects(ws, case, code):
    alice = await ws.user("alice")
    eve = await ws.user("eve")
    board, _ = await ws.board(alice)
    cookie, origin = alice.cookie, "http://vwk.test"
    if case == "no cookie":
        cookie = None
    elif case == "bad origin":
        origin = "http://evil.test"
    elif case == "no origin":
        origin = None
    elif case == "stranger":
        cookie = eve.cookie
    conn = await ws.raw(board, cookie, origin)
    await conn.wait_closed()
    assert conn.close_code == code


async def test_handshake_unknown_board(ws):
    alice = await ws.user("alice")
    for board in (uuid7(), "not-a-uuid"):
        conn = await ws.raw(board, alice.cookie)
        await conn.wait_closed()
        assert conn.close_code == 4404


async def test_handshake_expired_or_unknown_session(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    conn = await ws.raw(board, "made-up-token")
    await conn.wait_closed()
    assert conn.close_code == 4401


async def test_first_message_must_be_hello(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    conn = await ws.raw(board, alice.cookie)
    await conn.send('{"t": "ping"}')
    await conn.wait_closed()
    assert conn.close_code == 1008


# --- welcome, presence ------------------------------------------------------------------------


async def test_welcome_and_presence(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, _ = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    assert a.messages[0] == {
        "t": "welcome",
        "seq": 0,
        "user_id": str(alice.id),
        "role": "owner",
        "presence": [{"user_id": str(alice.id), "username": "alice"}],
        "cursors": [],
    }
    b = await ws.connect(bob, board)
    welcome = b.messages[0]
    assert [u["username"] for u in welcome["presence"]] == ["alice", "bob"]
    joined = await a.expect("presence")
    assert [u["username"] for u in joined["users"]] == ["alice", "bob"]

    # A second tab of bob's changes nobody's presence list.
    b2 = await ws.connect(bob, board)
    await b2.close()
    await b.close()
    left = await a.expect("presence")
    assert [u["username"] for u in left["users"]] == ["alice"]
    assert [m["t"] for m in a.messages].count("presence") == 2


async def test_cursors_reach_the_other_tabs(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, _ = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    b = await ws.connect(bob, board)
    card = str(uuid7())
    await a.send({"t": "cursor", "card_id": card})
    moved = await b.expect("cursor")
    assert moved == {
        "t": "cursor",
        "client_id": moved["client_id"],
        "user_id": str(alice.id),
        "username": "alice",
        "card_id": card,
    }
    # The same card again sends nothing; the sender never hears its own cursor.
    await a.send({"t": "cursor", "card_id": card})
    await a.send({"t": "ping"})
    await a.expect("pong")
    assert not any(m["t"] == "cursor" for m in a.messages)

    # A newcomer gets the cursors in its welcome.
    c = await ws.connect(bob, board)
    assert [(x["username"], x["card_id"]) for x in c.messages[0]["cursors"]] == [("alice", card)]

    # Selecting nothing, then leaving, clears it for the others.
    await a.send({"t": "cursor", "card_id": None})
    await b.expect("cursor", lambda m: m["card_id"] is None)
    await a.send({"t": "cursor", "card_id": card})
    await b.expect("cursor", lambda m: m["card_id"] == card)
    await a.close()
    left = await c.expect("cursor", lambda m: m["card_id"] is None)
    assert left["username"] == "alice"


async def test_bad_cursor_closes(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    a = await ws.connect(alice, board)
    await a.send({"t": "cursor", "card_id": "not-a-uuid"})
    assert await a.closed() == 1008


async def test_ping_pong(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    a = await ws.connect(alice, board)
    await a.send({"t": "ping"})
    await a.expect("pong")


# --- ops --------------------------------------------------------------------------------------


async def test_event_reaches_everyone_then_ack(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    a2 = await ws.connect(alice, board)  # alice's other tab
    b = await ws.connect(bob, board)
    op_id = await a.op("card.create", new_card(todo, "hello"))
    ack = await a.answer(op_id)
    assert ack == {"t": "ack", "op_id": op_id, "seq": 1}
    for c in (a, a2, b):
        ev = await c.event_for(op_id)
        assert ev["seq"] == 1
        assert ev["client_id"] == str(a.client_id)
        assert ev["actor"] == {"id": str(alice.id), "username": "alice"}
        assert ev["data"]["card"]["title"] == "hello"
        assert ev["data"]["card"]["number"] == 1
    # The sender's event comes before its ack.
    kinds = [m["t"] for m in a.messages if m.get("op_id") == op_id]
    assert kinds == ["event", "ack"]


async def test_reject_carries_code_message_current(ws):
    alice = await ws.user("alice")
    board, (todo, doing, _) = await ws.board(alice)
    a = await ws.connect(alice, board)
    created = await a.op("card.create", new_card(todo))
    card = (await a.event_for(created))["data"]["card"]
    deleted = await a.op("card.delete", {"id": card["id"]})
    await a.answer(deleted)
    moved = await a.op("card.move", {"id": card["id"], "status_id": doing})
    rej = await a.answer(moved)
    assert rej == {
        "t": "reject",
        "op_id": moved,
        "code": "gone",
        "message": "#1 was deleted by alice",
        "current": None,
    }
    # A reject consumes no seq: the next op gets 3.
    again = await a.op("card.create", new_card(todo))
    assert (await a.answer(again))["seq"] == 3


async def test_invalid_op_is_rejected_not_fatal(ws):
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    bad = await a.op("card.create", {"id": uuid7(), "status_id": todo, "title": ""})
    rej = await a.answer(bad)
    assert rej["code"] == "validation" and rej["current"] is None
    good = await a.op("card.create", new_card(todo))
    assert (await a.answer(good))["t"] == "ack"


async def test_garbage_closes(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    a = await ws.connect(alice, board)
    await a.conn.send("{not json")
    assert await a.closed() == 1003


async def test_rest_op_reaches_sockets(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    b = await ws.connect(bob, board)
    body = op_body("card.create", new_card(todo, "via REST"))
    r = await alice.http.post(f"/api/boards/{board}/ops", json=body)
    assert r.status_code == 200, r.text
    ev = await b.event_for(body["op"]["op_id"])
    assert ev["data"]["card"]["title"] == "via REST"


async def test_resend_same_op_id_gets_stored_ack_once(ws):
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    data = new_card(todo)
    op_id = await a.op("card.create", data)
    first = await a.answer(op_id)
    await a.op("card.create", data, op_id=op_id)
    second = await a.answer(op_id)
    assert first == second
    assert len([e for e in a.events() if e["op_id"] == op_id]) == 1


# --- replay and resync ------------------------------------------------------------------


async def _make_events(c, status, n) -> list[str]:
    ids = [await c.op("card.create", new_card(status, f"c{i}")) for i in range(n)]
    for op_id in ids:
        await c.answer(op_id)
    return ids


async def test_reconnect_replays_missed_events(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, (todo, *_) = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    await _make_events(a, todo, 2)
    # bob loaded the board at seq 2, then alice wrote 3 more.
    missed = await _make_events(a, todo, 3)
    b = await ws.connect(bob, board, last_seq=2)
    assert b.messages[0]["seq"] == 5
    await b.event_for(missed[-1])
    assert [e["seq"] for e in b.events()] == [3, 4, 5]
    assert [e["op_id"] for e in b.events()] == missed
    # Live events follow the replay with no gap.
    live = await a.op("card.create", new_card(todo))
    assert (await b.event_for(live))["seq"] == 6


async def test_a_long_cyrillic_replay_becomes_a_resync(ws):
    """JSON sends `я` as six characters. Measured as one, the replay passed its limit, then
    overflowed the socket's queue: closed with 1013, again on every reconnect."""
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    for _ in range(40):
        await a.answer(await a.op("card.create", new_card(todo, description="я" * 20_000)))
    b = await ws.connect(alice, board, last_seq=1)
    await b.expect("resync")
    assert b.events() == []
    c = await ws.connect(alice, board, last_seq=38)  # a short one is still replayed
    await c.expect("event", lambda m: m["seq"] == 40)


def test_waiting_messages_are_counted_per_user():
    used, user = Counter(), uuid7()
    one, two = (_Inbox(INBOX_MAX + 1, used, user) for _ in range(2))
    half = "x" * (INBOX_MAX_CHARS // 2)
    one.put_nowait(half)
    two.put_nowait(half)
    assert not one.fits("x") and not two.fits("x")
    assert _Inbox(INBOX_MAX + 1, used, uuid7()).fits("x")  # someone else
    two.put_nowait(None)
    two.drop()  # its socket is gone
    assert one.fits(half) and not one.fits(half + "x")
    one.get_nowait()
    assert not used


async def test_up_to_date_hello_gets_no_replay(ws):
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    await _make_events(a, todo, 2)
    b = await ws.connect(alice, board, last_seq=2)
    await b.send({"t": "ping"})
    await b.expect("pong")
    assert [m["t"] for m in b.messages] == ["welcome", "pong"]


async def test_resync_after_trim(ws, engine):
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    await _make_events(a, todo, 5)
    async with AsyncSession(engine) as db:
        await trim_events(db, keep=2)  # seqs 4 and 5 remain
    b = await ws.connect(alice, board, last_seq=2)
    await b.expect("resync")
    assert b.events() == []
    c = await ws.connect(alice, board, last_seq=3)  # 4 and 5 are enough
    await c.expect("event", lambda m: m["seq"] == 5)
    assert not any(m["t"] == "resync" for m in c.messages)


async def test_last_seq_ahead_of_board_resyncs(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    b = await ws.connect(alice, board, last_seq=7)
    await b.expect("resync")


# --- closes ------------------------------------------------------------------------------


async def test_logout_closes_that_sessions_sockets(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, _ = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    b = await ws.connect(bob, board)
    r = await alice.http.post("/api/auth/logout")
    assert r.status_code == 204
    assert await a.closed() == 4401
    await b.expect("presence", lambda m: [u["username"] for u in m["users"]] == ["bob"])
    assert not b.conn.close_code


async def test_board_delete_closes_its_sockets(ws):
    alice = await ws.user("alice")
    bob = await ws.user("bob")
    board, _ = await ws.board(alice, bob)
    a = await ws.connect(alice, board)
    b = await ws.connect(bob, board)
    r = await alice.http.delete(f"/api/boards/{board}")
    assert r.status_code == 204
    assert await a.closed() == 4404
    assert await b.closed() == 4404


async def test_op_flood_closes_4429(ws):
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    await asyncio.gather(*(a.op("card.create", new_card(todo)) for _ in range(60)))
    assert await a.closed() == 4429


async def test_oversized_message_closes(ws):
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    await a.send({"t": "ping", "pad": "x" * 140_000})
    assert await a.closed() == 1009


async def test_compression_is_never_negotiated(ws):
    """A small compressed frame can unpack to megabytes, even on a refused socket."""
    async with connect(
        f"{ws.server.ws_base}/api/boards/x/ws",
        additional_headers={"Origin": "http://evil.test"},
        compression="deflate",
        proxy=None,
    ) as c:
        assert "Sec-WebSocket-Extensions" not in c.response.headers


async def test_an_op_that_cant_be_stored_is_rejected_and_the_socket_lives(ab):
    _, _, _, _, (todo, *_), a, _ = ab
    op = await a.op("card.create", new_card(todo, "a\0b"))
    answer = await a.answer(op)
    assert (answer["t"], answer["code"]) == ("reject", "validation")
    op = await a.op("card.create", new_card(todo, "fine"))
    assert (await a.answer(op))["t"] == "ack"


async def test_deeply_nested_json_closes_the_socket(ab):
    *_, a, _ = ab
    await a.conn.send("[" * 100_000)
    assert await a.closed() == 1003


async def test_a_client_far_behind_resyncs_and_stays(ws, engine):
    """It used to get the whole log at once, overflow its own outbox and reconnect forever."""
    alice = await ws.user("alice")
    board, (todo, *_) = await ws.board(alice)
    a = await ws.connect(alice, board)
    await a.answer(await a.op("card.create", new_card(todo)))
    async with engine.begin() as conn:  # 1500 more events
        await conn.exec_driver_sql(
            "INSERT INTO board_events (board_id, seq, op_id, client_id, actor_id, kind, payload)"
            " SELECT board_id, n, gen_random_uuid(), client_id, actor_id, kind, payload"
            " FROM board_events, generate_series(2, 1501) n"
        )
        await conn.exec_driver_sql("UPDATE boards SET seq = 1501")
    late = await ws.connect(alice, board, last_seq=1)
    await late.expect("resync")
    await late.send({"t": "ping"})
    await late.expect("pong")
    near = await ws.connect(alice, board, last_seq=1400)
    for _ in range(101):
        await near.expect("event")


async def test_a_user_can_only_open_so_many_sockets(ws):
    alice = await ws.user("alice")
    board, _ = await ws.board(alice)
    for _ in range(SOCKETS_PER_USER):
        await ws.connect(alice, board)
    extra = await ws.connect(alice, board, welcome=False)
    assert await extra.closed() == 4429


async def test_http_ops_waiting_for_the_board_dont_starve_the_sockets(ab):
    """More waiters than the pool has connections, and socket ops that need one each."""
    ws, alice, _, board, (todo, *_), a, b = ab
    url = f"/api/boards/{board}/ops"

    async def http_op():
        return await alice.http.post(url, json=op_body("card.create", new_card(todo)))

    async def ws_op(c):
        return await c.answer(await c.op("card.create", new_card(todo)))

    async with asyncio.timeout(20):
        answers = await asyncio.gather(
            *(http_op() for _ in range(60)), *(ws_op(c) for c in (a, b) * 5)
        )
    assert all(r.status_code == 200 for r in answers[:60])
    assert all(m["t"] == "ack" for m in answers[60:])
