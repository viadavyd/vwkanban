"""Members API (plan §3.1): list for members; add, remove and roles for the owner."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.api.helpers import add_board, add_member, add_user
from tests.api.ops_helpers import PW, create, login_as, op_body, send
from vwkanban.auth.models import User
from vwkanban.boards.deps import load_membership
from vwkanban.csvio.import_ import parse
from vwkanban.errors import ApiError
from vwkanban.ids import uuid7
from vwkanban.sync.ops import apply_import, apply_op
from vwkanban.sync.schemas import CardCreate


@pytest.fixture
async def setup(engine, make_client):
    alice = await add_user(engine, "alice", PW)
    bob = await add_user(engine, "bob", PW)
    board, _ = await add_board(engine, alice, "Shared")
    async with make_client() as a, make_client() as b:
        await login_as(a, "alice")
        await login_as(b, "bob")
        yield a, b, board, alice, bob


async def test_add_list_remove(setup):
    a, b, board, alice, bob = setup
    assert (await b.get(f"/api/boards/{board}")).status_code == 404
    r = await a.post(f"/api/boards/{board}/members", json={"username": " Bob "})
    assert r.status_code == 201, r.text
    assert r.json() == {"user_id": str(bob), "username": "bob", "role": "editor"}

    listed = (await b.get(f"/api/boards/{board}/members")).json()
    assert listed == [
        {"user_id": str(alice), "username": "alice", "role": "owner"},
        {"user_id": str(bob), "username": "bob", "role": "editor"},
    ]
    assert (await b.get(f"/api/boards/{board}")).status_code == 200
    # bob's dashboard shows the board as an editor's.
    assert [x["role"] for x in (await b.get("/api/boards")).json()] == ["editor"]

    assert (await a.delete(f"/api/boards/{board}/members/{bob}")).status_code == 204
    assert (await b.get(f"/api/boards/{board}")).status_code == 404


async def test_unknown_user_is_404(setup):
    a, _, board, *_ = setup
    r = await a.post(f"/api/boards/{board}/members", json={"username": "nobody"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


async def test_adding_twice_is_conflict(setup):
    a, _, board, *_ = setup
    assert (
        await a.post(f"/api/boards/{board}/members", json={"username": "bob"})
    ).status_code == 201
    r = await a.post(f"/api/boards/{board}/members", json={"username": "bob"})
    assert r.status_code == 409


async def test_owner_cant_be_removed(setup):
    a, _, board, alice, _ = setup
    r = await a.delete(f"/api/boards/{board}/members/{alice}")
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "the board owner can't be removed"


async def test_removing_a_non_member_is_404(setup):
    a, _, board, _, bob = setup
    assert (await a.delete(f"/api/boards/{board}/members/{bob}")).status_code == 404


async def test_editor_can_list_but_not_change(setup, engine):
    a, b, board, alice, bob = setup
    await add_member(engine, board, bob, "editor")
    await add_user(engine, "carol", PW)
    assert (await b.get(f"/api/boards/{board}/members")).status_code == 200
    r = await b.post(f"/api/boards/{board}/members", json={"username": "carol"})
    assert r.status_code == 403
    assert (await b.delete(f"/api/boards/{board}/members/{bob}")).status_code == 403


async def test_op_racing_removal_is_forbidden(setup, engine):
    """apply_op re-checks membership under the board lock: an op whose access check ran
    before the member was removed is refused, and writes nothing."""
    a, _, board, _, bob = setup
    await add_member(engine, board, bob, "editor")
    async with AsyncSession(engine, expire_on_commit=False) as db:
        user = await db.get_one(User, bob)
        member = await load_membership(db, board, user)
        assert member is not None
        assert (await a.delete(f"/api/boards/{board}/members/{bob}")).status_code == 204
        statuses = (await a.get(f"/api/boards/{board}")).json()["statuses"]
        op = CardCreate(
            op_id=uuid7(),
            kind="card.create",
            base_seq=0,
            data={"id": uuid7(), "status_id": statuses[0]["id"], "title": "late"},
        )
        with pytest.raises(ApiError) as e:
            await apply_op(db, member, uuid7(), op)
    assert e.value.status_code == 403 and e.value.code == "forbidden"
    assert (await a.get(f"/api/boards/{board}")).json()["cards"] == []


# --- roles: editor / viewer -----------------------------------------------------------------


async def set_role(c, board, user, role):
    return await c.patch(f"/api/boards/{board}/members/{user}", json={"role": role})


async def test_owner_switches_a_member_between_editor_and_viewer(setup, engine):
    a, b, board, _, bob = setup
    await add_member(engine, board, bob, "editor")
    for role in ("viewer", "viewer", "editor"):  # the same role again is fine
        r = await set_role(a, board, bob, role)
        assert r.status_code == 200, r.text
        assert r.json() == {"user_id": str(bob), "username": "bob", "role": role}
        members = (await b.get(f"/api/boards/{board}/members")).json()
        assert [m["role"] for m in members] == ["owner", role]
        assert (await b.get("/api/boards")).json()[0]["role"] == role


async def test_role_change_is_refused(setup, engine):
    a, b, board, alice, bob = setup
    assert (await set_role(a, board, bob, "viewer")).status_code == 404  # not a member
    assert (await set_role(b, board, alice, "viewer")).status_code == 404  # bob: a stranger
    await add_member(engine, board, bob, "viewer")
    assert (await set_role(b, board, bob, "editor")).status_code == 403  # nor for oneself
    r = await set_role(a, board, alice, "viewer")
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "the board owner's role can't be changed"
    assert (await set_role(a, board, bob, "owner")).status_code == 422
    members = (await a.get(f"/api/boards/{board}/members")).json()
    assert [m["role"] for m in members] == ["owner", "viewer"]


async def test_viewer_reads_but_every_write_is_refused(setup, engine):
    a, b, board, _, bob = setup
    todo = (await a.get(f"/api/boards/{board}")).json()["statuses"][0]["id"]
    card = await create(a, board, todo, "x")
    await add_member(engine, board, bob, "viewer")
    before = (await a.get(f"/api/boards/{board}")).json()

    for kind, data in (
        ("card.create", {"id": uuid7(), "status_id": todo, "title": "no"}),
        ("card.update", {"id": card["id"], "fields": {"title": "no"}}),
        ("card.move", {"id": card["id"], "status_id": todo}),
        ("card.delete", {"id": card["id"]}),
        ("card.restore", {"id": card["id"]}),
        ("status.create", {"id": uuid7(), "name": "No", "color": "red"}),
        ("status.update", {"id": todo, "name": "No"}),
        ("status.move", {"id": todo}),
        ("status.delete", {"id": todo}),
    ):
        r = await send(b, board, kind, data, undo=kind == "card.restore")
        assert r.status_code == 403, (kind, r.text)
        assert r.json()["error"]["code"] == "forbidden"
        assert r.json()["error"]["message"] == "you can only view this board"
    for q in ("", "?dry_run=1"):
        r = await b.post(
            f"/api/boards/{board}/import{q}",
            content=b"title\r\nno\r\n",
            headers={"Content-Type": "text/csv"},
        )
        assert r.status_code == 403, r.text

    for path in ("", "/history", "/members", "/export.csv"):
        assert (await b.get(f"/api/boards/{board}{path}")).status_code == 200
    assert (await b.get(f"/api/boards/{board}")).json() == before  # the seq too


async def test_resend_after_a_demotion_gets_its_ack(setup, engine):
    """The op was applied but its ack got lost; then bob became a viewer. The resend still
    gets the stored ack, a new op doesn't."""
    a, b, board, _, bob = setup
    await add_member(engine, board, bob, "editor")
    todo = (await a.get(f"/api/boards/{board}")).json()["statuses"][0]["id"]
    body = op_body("card.create", {"id": uuid7(), "status_id": todo, "title": "mine"})
    first = await b.post(f"/api/boards/{board}/ops", json=body)
    assert first.status_code == 200, first.text
    assert (await set_role(a, board, bob, "viewer")).status_code == 200

    again = await b.post(f"/api/boards/{board}/ops", json=body)
    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    new = await send(b, board, "card.create", {"id": uuid7(), "status_id": todo, "title": "no"})
    assert new.status_code == 403


async def test_writes_racing_a_demotion_are_forbidden(setup, engine):
    """The role is read again under the board lock: a write whose access check still saw an
    editor is refused."""
    a, _, board, _, bob = setup
    await add_member(engine, board, bob, "editor")
    todo = (await a.get(f"/api/boards/{board}")).json()["statuses"][0]["id"]
    async with AsyncSession(engine, expire_on_commit=False) as db:
        member = await load_membership(db, board, await db.get_one(User, bob))
        assert member is not None and member.role == "editor"
        assert (await set_role(a, board, bob, "viewer")).status_code == 200
        op = CardCreate(
            op_id=uuid7(),
            kind="card.create",
            base_seq=0,
            data={"id": uuid7(), "status_id": todo, "title": "late"},
        )
        parsed = parse(b"title\r\nlate\r\n")
        for write in (
            apply_op(db, member, uuid7(), op),
            apply_import(db, member, uuid7(), parsed),
            apply_import(db, member, uuid7(), parsed, dry_run=True),
        ):
            with pytest.raises(ApiError) as e:
                await write
            assert e.value.status_code == 403 and e.value.code == "forbidden"
    assert (await a.get(f"/api/boards/{board}")).json()["cards"] == []
