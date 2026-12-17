"""`vwk user remove|enable` (plan §3.7): disabling a user and handing over their boards."""

import asyncio
import importlib.util
import uuid
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.api.helpers import add_board, add_member, add_user
from tests.api.ops_helpers import PW, create, login_as
from tests.api.test_cli import vwk
from tests.conftest import BACKEND_DIR, make_settings
from vwkanban.auth.bootstrap import ensure_admin
from vwkanban.boards.handover import remove_user
from vwkanban.db import make_sessionmaker


async def rows(engine, sql: str, **params):
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), params)).all()


async def members(engine, board: uuid.UUID) -> dict[str, str]:
    return dict(
        tuple(r)
        for r in await rows(
            engine,
            "SELECT u.username::text, m.role FROM board_members m JOIN users u ON u.id = m.user_id"
            " WHERE m.board_id = :b",
            b=board,
        )
    )


async def added(engine, board, user, at: str | None) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE board_members SET added_at = CAST(CAST(:at AS text) AS timestamptz)"
                " WHERE board_id = :b AND user_id = :u"
            ),
            {"at": at, "b": board, "u": user},
        )


async def waiting_for_a_lock(engine) -> None:
    """Until some backend of this database is blocked on a lock."""
    async with asyncio.timeout(5):
        while not await rows(  # noqa: ASYNC110 (the state is in Postgres, no event to await)
            engine,
            "SELECT 1 FROM pg_stat_activity WHERE datname = current_database()"
            " AND wait_event_type = 'Lock'",
        ):
            await asyncio.sleep(0.02)


@pytest.fixture
async def team(engine):
    ids = {n: await add_user(engine, n, PW) for n in ("alice", "bob", "carol", "dave")}
    return SimpleNamespace(**ids)


async def test_remove_passes_boards_on_and_disables(database_url, engine, make_client, team):
    board, (todo, *_) = await add_board(engine, team.alice, "Plans")
    await add_member(engine, board, team.carol, "editor")
    await add_member(engine, board, team.bob, "editor")
    shared, _ = await add_board(engine, team.dave, "Dave's")
    await add_member(engine, shared, team.alice, "editor")

    async with make_client() as a, make_client() as c, make_client() as d:
        await login_as(a, "alice")
        await login_as(c, "carol")
        await login_as(d, "dave")
        card = await create(a, board, todo, "by alice")

        r = vwk(database_url, "user", "remove", "Alice")
        assert r.returncode == 0, r.stderr
        assert f"board 'Plans' ({board}) now belongs to carol" in r.stdout
        assert "disabled alice" in r.stdout

        # carol was added first. alice is off every board; her card stays.
        assert await members(engine, board) == {"carol": "owner", "bob": "editor"}
        assert await members(engine, shared) == {"dave": "owner"}
        cards = (await c.get(f"/api/boards/{board}")).json()["cards"]
        assert [x["id"] for x in cards] == [card["id"]]
        assert (await c.patch(f"/api/boards/{board}", json={"title": "Mine"})).status_code == 200

        # Logged out, and logging in looks like a wrong password.
        assert (await a.get("/api/auth/me")).status_code == 401
        assert await rows(engine, "SELECT 1 FROM sessions WHERE user_id = :u", u=team.alice) == []
        right = await a.post("/api/auth/login", json={"username": "alice", "password": PW})
        wrong = await a.post("/api/auth/login", json={"username": "alice", "password": "nope-no"})
        assert right.status_code == wrong.status_code == 401
        assert right.json() == wrong.json()

        # Can't be added to a board: the same answer as for an unknown name.
        r = await d.post(f"/api/boards/{shared}/members", json={"username": "alice"})
        assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found")

        listed = vwk(database_url, "user", "list").stdout.splitlines()
        assert [(x.split("\t")[0], x.endswith("\tdisabled")) for x in listed] == [
            ("alice", True),
            ("bob", False),
            ("carol", False),
            ("dave", False),
        ]
        again = vwk(database_url, "user", "remove", "alice")
        assert (again.returncode, "already disabled" in again.stderr) == (1, True)
        taken = vwk(database_url, "user", "create", "alice", "--password-stdin", stdin=f"{PW}\n")
        assert (taken.returncode, "already exists" in taken.stderr) == (1, True)

        r = vwk(database_url, "user", "enable", "alice")
        assert r.returncode == 0, r.stderr
        await login_as(a, "alice")
        assert (await a.get("/api/boards")).json() == []  # no board comes back
        again = vwk(database_url, "user", "enable", "alice")
        assert (again.returncode, "not disabled" in again.stderr) == (1, True)


async def test_remove_is_refused_if_a_board_has_no_other_member(database_url, engine, team):
    shared, _ = await add_board(engine, team.alice, "Shared")
    await add_member(engine, shared, team.bob, "editor")
    alone, _ = await add_board(engine, team.alice, "Diary")
    alone2, _ = await add_board(engine, team.alice, "Taxes")

    r = vwk(database_url, "user", "remove", "alice")
    assert r.returncode == 1
    assert f"Diary  ({alone})" in r.stderr
    assert f"Taxes  ({alone2})" in r.stderr
    assert str(shared) not in r.stderr
    # Nothing changed, the board that could have been passed on included.
    assert await members(engine, shared) == {"alice": "owner", "bob": "editor"}
    assert await members(engine, alone) == {"alice": "owner"}
    assert await rows(engine, "SELECT 1 FROM users WHERE disabled_at IS NOT NULL") == []


def test_unknown_names(database_url):
    for action in ("remove", "enable"):
        r = vwk(database_url, "user", action, "nobody")
        assert (r.returncode, "no user 'nobody'" in r.stderr) == (1, True)


@pytest.mark.parametrize(
    ("dates", "disabled", "heir"),
    [
        ({"bob": "2026-02-01", "carol": "2026-01-01", "dave": "2026-03-01"}, None, "carol"),
        ({"bob": "2026-01-01", "carol": None, "dave": "2026-02-01"}, None, "carol"),
        ({"bob": "2026-01-01", "carol": None, "dave": None}, None, "carol"),  # tie: by name
        ({"bob": "2026-02-01", "carol": "2026-01-01", "dave": "2026-01-01"}, None, "carol"),
        ({"bob": "2026-02-01", "carol": "2026-01-01", "dave": "2026-03-01"}, "carol", "bob"),
    ],
)
async def test_heir_order(engine, team, dates, disabled, heir):
    board, _ = await add_board(engine, team.alice, "B")
    for name, at in dates.items():
        await add_member(engine, board, getattr(team, name), "editor")
        await added(engine, board, getattr(team, name), at)
    if disabled:
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE users SET disabled_at = now() WHERE username = :n"), {"n": disabled}
            )
    async with make_sessionmaker(engine)() as db:
        assert [h.new_owner for h in await remove_user(db, team.alice)] == [heir]
        await db.commit()
    roles = await members(engine, board)
    assert [n for n, role in roles.items() if role == "owner"] == [heir]


async def test_removed_admin_is_not_created_again(database_url, engine):
    creds = {"admin_username": "admin", "admin_password": "change-me-too"}
    settings = make_settings(database_url, **creds)
    assert await ensure_admin(make_sessionmaker(engine), settings) is True
    assert vwk(database_url, "user", "remove", "admin").returncode == 0  # the only user
    assert await ensure_admin(make_sessionmaker(engine), settings) is False
    (user,) = await rows(engine, "SELECT username, disabled_at FROM users")
    assert user.username == "admin"
    assert user.disabled_at is not None


# --- races: each request passes its first checks, then waits for the removal's locks ------


async def race_with_removal(engine, user_id, request):
    """Runs `request` while an uncommitted removal of `user_id` holds its locks."""
    async with AsyncSession(engine) as db:
        assert await remove_user(db, user_id) is not None
        task = asyncio.create_task(request)
        await waiting_for_a_lock(engine)
        await db.commit()
    return await task


async def test_owner_cant_remove_the_new_owner(engine, make_client, team):
    board, _ = await add_board(engine, team.alice, "B")
    await add_member(engine, board, team.bob, "editor")
    async with make_client() as a:
        await login_as(a, "alice")
        r = await race_with_removal(
            engine, team.alice, a.delete(f"/api/boards/{board}/members/{team.bob}")
        )
    assert r.status_code == 404
    assert await members(engine, board) == {"bob": "owner"}


async def test_user_being_removed_cant_be_added(engine, make_client, team):
    board, _ = await add_board(engine, team.alice, "B")
    async with make_client() as a:
        await login_as(a, "alice")
        r = await race_with_removal(
            engine, team.bob, a.post(f"/api/boards/{board}/members", json={"username": "bob"})
        )
    assert r.status_code == 404
    assert await members(engine, board) == {"alice": "owner"}


async def test_user_being_removed_cant_create_a_board_or_log_in(engine, make_client, team):
    async with make_client() as b:
        await login_as(b, "bob")
        r = await race_with_removal(engine, team.bob, b.post("/api/boards", json={"title": "x"}))
        assert r.status_code == 401
        assert await rows(engine, "SELECT 1 FROM boards") == []
        r = await race_with_removal(
            engine,
            team.carol,
            b.post("/api/auth/login", json={"username": "carol", "password": PW}),
        )
        assert r.status_code == 401
        assert await rows(engine, "SELECT 1 FROM sessions") == []


async def test_removing_the_heir_at_the_same_time(engine, team):
    """alice and bob each own a board the other is on; carol is on both. Whoever goes
    second sees the boards the first one left them."""
    b1, _ = await add_board(engine, team.alice, "B1")
    b2, _ = await add_board(engine, team.bob, "B2")
    await add_member(engine, b1, team.bob, "editor")
    await add_member(engine, b2, team.alice, "editor")
    for b in (b1, b2):
        await add_member(engine, b, team.carol, "editor")

    async def remove(user_id):
        async with AsyncSession(engine) as db:
            await remove_user(db, user_id)
            await db.commit()

    await asyncio.gather(remove(team.alice), remove(team.bob))
    assert await members(engine, b1) == {"carol": "owner"}
    assert await members(engine, b2) == {"carol": "owner"}


async def test_editors_inherit_before_viewers(engine, team):
    both, _ = await add_board(engine, team.alice, "An editor too")
    await add_member(engine, both, team.bob, "viewer")
    await added(engine, both, team.bob, None)  # the earliest of all, but a viewer
    for name, at in (("dave", "2026-02-01"), ("carol", "2026-01-01")):
        await add_member(engine, both, getattr(team, name), "editor")
        await added(engine, both, getattr(team, name), at)
    viewers, _ = await add_board(engine, team.alice, "Viewers only")
    for name, at in (("bob", "2026-02-01"), ("dave", "2026-01-01")):
        await add_member(engine, viewers, getattr(team, name), "viewer")
        await added(engine, viewers, getattr(team, name), at)

    async with AsyncSession(engine) as db:
        await remove_user(db, team.alice)
        await db.commit()
    assert await members(engine, both) == {"bob": "viewer", "carol": "owner", "dave": "editor"}
    assert await members(engine, viewers) == {"bob": "viewer", "dave": "owner"}


# --- migrations 0007 and 0008 ---------------------------------------------------------------


def migration(name: str):
    path = BACKEND_DIR / f"migrations/versions/{name}.py"
    spec = importlib.util.spec_from_file_location(f"m{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(step):
    def inner(conn):
        with Operations.context(MigrationContext.configure(conn)):
            step()

    return inner


async def test_migration_leaves_existing_members_undated(engine):
    """Runs the migration on a copy of the old tables in a scratch schema."""
    m0007 = migration("0007_user_removal")

    async with engine.connect() as conn:
        await conn.execute(text("CREATE SCHEMA scratch_0007"))
        await conn.execute(text("SET LOCAL search_path TO scratch_0007"))
        await conn.execute(text("CREATE TABLE users (id int)"))
        await conn.execute(text("CREATE TABLE board_members (user_id int)"))
        await conn.execute(text("INSERT INTO board_members VALUES (1)"))
        await conn.run_sync(run(m0007.upgrade))
        await conn.execute(text("INSERT INTO board_members (user_id) VALUES (2)"))
        dated = await conn.execute(
            text("SELECT added_at IS NOT NULL FROM board_members ORDER BY user_id")
        )
        assert dated.scalars().all() == [False, True]
        await conn.run_sync(run(m0007.downgrade))
        await conn.execute(text("INSERT INTO board_members VALUES (3)"))
        await conn.rollback()  # the schema goes with it


async def test_viewer_migration_both_ways(engine):
    m0008 = migration("0008_viewer_role")
    roles = text("SELECT role FROM board_members ORDER BY role")
    async with engine.connect() as conn:
        await conn.execute(text("CREATE SCHEMA scratch_0008"))
        await conn.execute(text("SET LOCAL search_path TO scratch_0008"))
        await conn.execute(
            text(
                "CREATE TABLE board_members (role text,"
                " CONSTRAINT board_members_role CHECK (role IN ('owner', 'editor')))"
            )
        )
        await conn.execute(text("INSERT INTO board_members VALUES ('owner'), ('editor')"))
        await conn.run_sync(run(m0008.upgrade))
        assert (await conn.execute(roles)).scalars().all() == ["editor", "owner"]
        await conn.execute(text("INSERT INTO board_members VALUES ('viewer')"))
        await conn.run_sync(run(m0008.downgrade))
        assert (await conn.execute(roles)).scalars().all() == ["editor", "editor", "owner"]
        with pytest.raises(IntegrityError, match="board_members_role"):
            await conn.execute(text("INSERT INTO board_members VALUES ('viewer')"))
        await conn.rollback()  # the schema goes with it
