"""GET /history: the op log as compact rows (plan §3.1). Every op kind is written through
the API, so the rows are read from real payloads."""

import pytest
from sqlalchemy import text

from tests.api.helpers import add_board, add_member, add_user
from tests.api.ops_helpers import PW, create, login_as, send
from tests.api.test_cli import vwk
from vwkanban.ids import uuid7
from vwkanban.sync.schemas import Op

TAB = uuid7()  # one browser tab, so its own edits never conflict


@pytest.fixture
async def setup(engine, make_client):
    alice = await add_user(engine, "alice", PW)
    board, statuses = await add_board(engine, alice, "B")
    async with make_client() as c:
        await login_as(c, "alice")
        yield c, board, statuses


async def history(c, board, **params) -> dict:
    r = await c.get(f"/api/boards/{board}/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def latest(c, board) -> dict:
    """The newest row, without what is empty (and without its time)."""
    row = (await history(c, board, limit=1))["events"][0]
    assert row.pop("created_at")
    return {k: v for k, v in row.items() if v is False or v not in (None, [], 0)}


async def ok(c, board, kind, data, **kw) -> dict:
    r = await send(c, board, kind, data, client_id=TAB, **kw)
    assert r.status_code == 200, r.text
    return r.json()


async def test_every_op_kind(setup, database_url):
    c, board, (todo, doing, done) = setup
    seen = set()

    async def row(kind, data, **kw) -> dict:
        ack = await ok(c, board, kind, data, **kw)
        got = await latest(c, board)
        assert (got.pop("seq"), got.pop("actor"), got.pop("kind")) == (ack["seq"], "alice", kind)
        seen.add(kind)
        return got

    card_id, kid_id, extra_id = (str(uuid7()) for _ in range(3))
    card = {"card_id": card_id, "number": 1, "title": "card", "is_done": False}
    in_todo = {"column_id": str(todo), "column": "Todo"}

    data = {"id": card_id, "status_id": todo, "title": "card", "description": "secret " * 100}
    data["children"] = [{"id": kid_id, "title": "kid"}]
    assert await row("card.create", data) == {**card, **in_todo, "children": 1}
    assert "secret" not in (await c.get(f"/api/boards/{board}/history")).text

    extra = {"card_id": extra_id, "number": 3, "title": "extra", "parent_id": card_id}
    got = await row("card.create", {"id": extra_id, "parent_id": card_id, "title": "extra"})
    assert got == {**extra, "is_done": False}

    got = await row("card.update", {"id": card_id, "fields": {"title": "new", "date": None}})
    assert sorted(got.pop("fields")) == ["date", "title"]
    card["title"] = "new"
    assert got == {**card, **in_todo}
    got = await row("card.update", {"id": extra_id, "fields": {"is_done": True}})
    assert got == {**extra, "is_done": True, "fields": ["is_done"]}

    in_doing = {"column_id": str(doing), "column": "Doing"}
    assert await row("card.move", {"id": card_id, "status_id": doing}) == {**card, **in_doing}

    # A delete logs only ids; the number and title come from the soft-deleted card.
    got = await row("card.delete", {"id": extra_id})
    assert got == extra
    ack = await ok(c, board, "card.delete", {"id": card_id})
    got = await latest(c, board)
    assert got == {
        "seq": ack["seq"],
        "actor": "alice",
        "kind": "card.delete",
        "card_id": card_id,
        "number": 1,
        "title": "new",
        "children": 1,
    }
    got = await row("card.restore", {"id": card_id}, undo=True, base_seq=ack["seq"])
    assert got == {**card, **in_doing, "children": 1}

    col = str(uuid7())
    got = await row("status.create", {"id": col, "name": "Review", "color": "red"})
    assert got == {"column_id": col, "column": "Review"}
    got = await row("status.update", {"id": col, "name": "QA"})
    assert got == {"column_id": col, "column": "QA", "fields": ["name"]}
    got = await row("status.update", {"id": col, "color": "blue"})
    assert got == {"column_id": col, "column": "QA", "fields": ["color"]}
    assert await row("status.move", {"id": col, "before_id": todo}) == {
        "column_id": col,
        "column": "QA",
    }
    assert await row("status.delete", {"id": col}) == {"column_id": col}  # the name is gone

    r = await c.post(
        f"/api/boards/{board}/import",
        content=b"title,status\r\na,Todo\r\nb,Later\r\n",
        headers={"Content-Type": "text/csv"},
    )
    assert r.status_code == 200, r.text
    got = await latest(c, board)
    assert got == {
        "seq": r.json()["seq"],
        "actor": "alice",
        "kind": "board.import",
        "imported": 2,
        "columns_created": 1,
    }
    live = (await c.get(f"/api/boards/{board}")).json()["cards"]
    a_number = live[0]["number"]
    sync = f"id,title,status\r\n{a_number},renamed,Todo\r\n,new,Todo\r\n"
    done = vwk(database_url, "board", "import", str(board), "--replace", stdin=sync)
    assert done.returncode == 0, done.stderr
    assert await latest(c, board) == {
        "seq": r.json()["seq"] + 1,
        "actor": "alice",
        "kind": "board.import",
        "imported": 1,
        "updated": 1,
        "removed": len(live) - 1,
    }

    # A new op kind needs a row here (and a sentence in frontend/src/lib/history.ts).
    kinds = {m.model_fields["kind"].annotation.__args__[0] for m in Op.__args__[0].__args__}
    assert seen == kinds


async def test_old_rows_keep_their_title_and_a_purged_card_has_none(setup):
    c, board, (todo, *_) = setup
    card = await create(c, board, todo, "before", client_id=TAB)
    await ok(c, board, "card.update", {"id": card["id"], "fields": {"title": "after"}})
    await ok(c, board, "card.delete", {"id": card["id"]})
    rows = (await history(c, board))["events"]
    assert [e["title"] for e in rows] == ["after", "after", "before"]

    await ok(c, board, "status.delete", {"id": todo})  # purges the deleted card
    rows = (await history(c, board))["events"]
    assert [e["kind"] for e in rows][:2] == ["status.delete", "card.delete"]
    assert (rows[1]["card_id"], rows[1]["number"], rows[1]["title"]) == (card["id"], None, None)
    assert (rows[3]["title"], rows[3]["column"]) == ("before", None)


async def test_paging(setup):
    c, board, (todo, *_) = setup
    assert await history(c, board) == {"events": [], "next_before": None}
    for i in range(5):
        await create(c, board, todo, f"c{i}")

    async def page(**params):
        r = await history(c, board, **params)
        return [e["seq"] for e in r["events"]], r["next_before"]

    assert await page() == ([5, 4, 3, 2, 1], None)
    assert await page(limit=2) == ([5, 4], 4)
    await create(c, board, todo, "meanwhile")  # doesn't shift the next page
    assert await page(limit=2, before=4) == ([3, 2], 2)
    assert await page(limit=2, before=2) == ([1], None)
    assert await page(limit=1, before=2) == ([1], None)  # exactly the last one
    assert await page(before=1) == ([], None)


async def test_limit_is_50_by_default_and_capped_at_100(setup, engine):
    c, board, _ = setup
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO board_events"
                " (board_id, seq, op_id, client_id, actor_id, kind, payload)"
                " SELECT b.id, n, gen_random_uuid(), gen_random_uuid(), b.created_by,"
                " 'board.import', jsonb_build_object('actor', jsonb_build_object('username', 'x'),"
                " 'data', jsonb_build_object('created', n, 'statuses_created', '[]'::jsonb))"
                " FROM boards b, generate_series(1, 120) n WHERE b.id = :b"
            ),
            {"b": board},
        )
    for params, n in (({}, 50), ({"limit": 100}, 100), ({"limit": 5000}, 100)):
        r = await history(c, board, **params)
        assert len(r["events"]) == n
        assert r["next_before"] == 121 - n


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": "x"}, {"before": 0}, {"before": 2**63}, {"before": "x"}]
)
async def test_bad_parameters(setup, params):
    c, board, _ = setup
    r = await c.get(f"/api/boards/{board}/history", params=params)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


async def test_only_this_board_and_the_name_of_a_removed_user(setup, engine, make_client):
    c, board, (todo, *_) = setup
    bob = await add_user(engine, "bob", PW)
    await add_member(engine, board, bob, "editor")
    other, (other_todo, *_) = await add_board(engine, bob, "Bob's")
    async with make_client() as b:
        await login_as(b, "bob")
        await create(b, board, todo, "shared")
        await create(b, other, other_todo, "private")
    async with engine.begin() as conn:  # as `vwk user remove` leaves them
        await conn.execute(text("UPDATE users SET disabled_at = now() WHERE id = :u"), {"u": bob})
        await conn.execute(text("DELETE FROM board_members WHERE user_id = :u"), {"u": bob})
    rows = (await history(c, board))["events"]
    assert [(e["actor"], e["title"]) for e in rows] == [("bob", "shared")]
