import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from tests.api.helpers import add_user
from vwkanban.auth import routes as auth_routes
from vwkanban.auth.sessions import SESSION_TTL
from vwkanban.limit import RateLimit

COOKIE_NAME = "vwk_session"

PW = "s3cret-pass"


async def login(c, username="alice", password=PW):
    return await c.post("/api/auth/login", json={"username": username, "password": password})


async def session_count(engine) -> int:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT count(*) FROM sessions"))).scalar_one()


# --- login / me / logout -------------------------------------------------------------


async def test_login_me_logout(client, engine):
    await add_user(engine, "alice", PW)
    r = await login(client)
    assert r.status_code == 200
    assert r.json()["username"] == "alice"
    assert client.cookies.get(COOKIE_NAME)

    r = await client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["username"] == "alice"

    r = await client.post("/api/auth/logout")
    assert r.status_code == 204
    assert await session_count(engine) == 0
    assert COOKIE_NAME not in client.cookies

    r = await client.get("/api/auth/me")
    assert r.status_code == 401
    assert r.json() == {"error": {"code": "unauthenticated", "message": "not logged in"}}


async def test_login_is_case_insensitive(client, engine):
    await add_user(engine, "alice", PW)
    r = await login(client, username="  ALICE ")
    assert r.status_code == 200


async def test_relogin_replaces_old_session(client, engine):
    await add_user(engine, "alice", PW)
    await login(client)
    await login(client)
    assert await session_count(engine) == 1


async def test_wrong_password_and_unknown_user_look_the_same(client, engine):
    await add_user(engine, "alice", PW)
    wrong = await login(client, password="nope-nope")
    unknown = await login(client, username="bob")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["error"]["code"] == "unauthenticated"
    assert "set-cookie" not in wrong.headers
    assert await session_count(engine) == 0


async def test_logout_without_session_clears_cookie(client):
    r = await client.post("/api/auth/logout")
    assert r.status_code == 204
    assert "max-age=0" in r.headers["set-cookie"].lower()


async def test_logout_with_expired_session_clears_cookie(client, engine):
    await add_user(engine, "alice", PW)
    await login(client)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
    r = await client.post("/api/auth/logout")
    assert r.status_code == 204
    header = r.headers["set-cookie"].lower()
    assert header.startswith(f"{COOKIE_NAME}=")
    assert "max-age=0" in header
    assert await session_count(engine) == 0


async def test_unknown_cookie_is_401(client):
    client.cookies.set(COOKIE_NAME, "forged")
    assert (await client.get("/api/auth/me")).status_code == 401


# --- expiry ------------------------------------------------------------------------


async def test_expired_session_is_rejected_and_deleted(client, engine):
    await add_user(engine, "alice", PW)
    await login(client)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
    r = await client.get("/api/auth/me")
    assert r.status_code == 401
    assert await session_count(engine) == 0


async def test_session_slides_when_older_than_a_day(client, engine):
    await add_user(engine, "alice", PW)
    await login(client)

    fresh = await client.get("/api/auth/me")
    assert "set-cookie" not in fresh.headers  # no write on every request

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE sessions SET expires_at = now() + interval '10 days'"))
    r = await client.get("/api/auth/me")
    assert r.status_code == 200
    assert f"{COOKIE_NAME}=" in r.headers["set-cookie"]
    async with engine.connect() as conn:
        expires = (await conn.execute(text("SELECT expires_at FROM sessions"))).scalar_one()
    assert expires > datetime.now(UTC) + SESSION_TTL - timedelta(minutes=1)


async def test_startup_purges_expired_sessions(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client() as c:
        await login(c)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 day'"))
    async with make_client() as c:
        async with c.app.router.lifespan_context(c.app):
            pass
    assert await session_count(engine) == 0


# --- Origin (CSRF) -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        (None, 403),
        ("http://evil.test", 403),
        ("https://vwk.test", 403),  # scheme differs
        ("http://vwk.test:8080", 403),  # port differs
        ("null", 403),
        ("http://vwk.test", 200),
        ("HTTP://VWK.TEST:80", 200),  # normalised
    ],
)
async def test_origin_check_on_post(make_client, engine, origin, status):
    await add_user(engine, "alice", PW)
    async with make_client(origin=origin) as c:
        r = await login(c)
    assert r.status_code == status
    if status == 403:
        assert r.json()["error"]["code"] == "forbidden"


async def test_get_needs_no_origin(make_client):
    async with make_client(origin=None) as c:
        assert (await c.get("/api/auth/config")).status_code == 200
        assert (await c.get("/api/healthz")).status_code == 200


async def test_origin_follows_public_url_port(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client(public_url="http://localhost:5173", origin="http://localhost:5173") as c:
        assert (await login(c)).status_code == 200


# --- signup flag -------------------------------------------------------------------


async def test_config_reports_signup_flag(make_client):
    async with make_client() as c:
        assert (await c.get("/api/auth/config")).json() == {"signup_enabled": False}
    async with make_client(allow_signup=True) as c:
        assert (await c.get("/api/auth/config")).json() == {"signup_enabled": True}


@pytest.mark.parametrize(
    "content",
    [
        '{"username": "carol", "password": "s3cret-pass"}',
        "{}",
        '{"username": "x", "password": "s3cret-pass"}',
        '{"username": "carol", "password": "short"}',
        "not json",
        "",
    ],
)
async def test_signup_404_when_disabled(client, engine, content):
    r = await client.post(
        "/api/auth/signup", content=content, headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one() == 0


async def test_signup_creates_user_and_logs_in(make_client, engine):
    async with make_client(allow_signup=True) as c:
        r = await c.post("/api/auth/signup", json={"username": "Carol", "password": PW})
        assert r.status_code == 200
        assert r.json()["username"] == "carol"
        assert (await c.get("/api/auth/me")).json()["username"] == "carol"
    async with make_client() as c:
        assert (await login(c, username="carol")).status_code == 200


async def test_signup_duplicate_is_409(make_client, engine):
    await add_user(engine, "carol", PW)
    async with make_client(allow_signup=True) as c:
        r = await c.post("/api/auth/signup", json={"username": "CAROL", "password": PW})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "conflict"


@pytest.mark.parametrize(
    "body",
    [
        {"username": "carol", "password": "short"},
        {"username": "x", "password": PW},
        {"username": "bad name", "password": PW},
        {"username": "carol"},
        "not json",
    ],
)
async def test_signup_validation(make_client, body):
    async with make_client(allow_signup=True) as c:
        if isinstance(body, str):
            r = await c.post("/api/auth/signup", content=body)
        else:
            r = await c.post("/api/auth/signup", json=body)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation"
    assert err["message"]


# --- cookie flags ------------------------------------------------------------------


def cookie_attrs(set_cookie: str) -> set[str]:
    return {p.strip().split("=")[0].lower() for p in set_cookie.split(";")[1:]}


async def test_cookie_flags_on_http(client, engine):
    await add_user(engine, "alice", PW)
    r = await login(client)
    header = r.headers["set-cookie"]
    attrs = cookie_attrs(header)
    assert {"httponly", "path", "max-age", "samesite"} <= attrs
    assert "samesite=lax" in header.lower()
    assert "secure" not in attrs


async def test_cookie_secure_on_https_public_url(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client(public_url="https://vwk.test", origin="https://vwk.test") as c:
        r = await login(c)
    assert r.status_code == 200
    attrs = cookie_attrs(r.headers["set-cookie"])
    assert {"secure", "httponly"} <= attrs
    # The prefix's rules: Secure, Path=/ and no Domain, or the browser drops the cookie.
    assert r.headers["set-cookie"].startswith("__Host-vwk_session=")
    assert "path=/;" in r.headers["set-cookie"].lower() and "domain" not in attrs


@pytest.mark.parametrize(
    ("public_url", "override", "secure"),
    [
        ("http://vwk.test", True, True),
        ("https://vwk.test", False, False),
    ],
)
async def test_cookie_secure_override(make_client, engine, public_url, override, secure):
    await add_user(engine, "alice", PW)
    origin = public_url
    async with make_client(public_url=public_url, origin=origin, cookie_secure=override) as c:
        r = await login(c)
    assert ("secure" in cookie_attrs(r.headers["set-cookie"])) is secure


async def test_logout_clears_cookie(client, engine):
    await add_user(engine, "alice", PW)
    await login(client)
    r = await client.post("/api/auth/logout")
    header = r.headers["set-cookie"].lower()
    assert header.startswith(f"{COOKIE_NAME}=")
    assert "max-age=0" in header


# --- storage -----------------------------------------------------------------------


async def test_stored_hash_is_argon2id(make_client, engine):
    async with make_client(allow_signup=True) as c:
        await c.post("/api/auth/signup", json={"username": "dave", "password": PW})
    async with engine.connect() as conn:
        h = (await conn.execute(text("SELECT password_hash FROM users"))).scalar_one()
        token_hash = (await conn.execute(text("SELECT id FROM sessions"))).scalar_one()
    assert h.startswith("$argon2id$")
    assert len(token_hash) == 64  # sha256 hex, never the raw token


# --- change your own password --------------------------------------------------------

NEW = "n3w-s3cret"


async def change(c, current=PW, new=NEW):
    return await c.post(
        "/api/auth/password", json={"current_password": current, "new_password": new}
    )


async def test_change_password_renews_this_session_and_ends_the_others(make_client, engine):
    await add_user(engine, "alice", PW)
    await add_user(engine, "bob", PW)
    async with make_client() as a, make_client() as a2, make_client() as b:
        await login(a)
        await login(a2)
        await login(b, username="bob")
        before = a.cookies[COOKIE_NAME]
        r = await change(a)
        assert r.status_code == 204, r.text
        assert a.cookies[COOKIE_NAME] != before
        async with make_client() as thief:  # who copied this browser's cookie
            thief.cookies.set(COOKIE_NAME, before)
            assert (await thief.get("/api/auth/me")).status_code == 401
        assert (await a.get("/api/auth/me")).status_code == 200
        assert (await a2.get("/api/auth/me")).status_code == 401
        assert (await b.get("/api/auth/me")).status_code == 200
        assert (await login(a2)).status_code == 401  # the old password
        assert (await login(a2, password=NEW)).status_code == 200


async def test_change_password_refuses_a_wrong_current_password(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client() as a, make_client() as a2:
        await login(a)
        await login(a2)
        r = await change(a, current="nope-nope")
        assert r.status_code == 403  # not 401: the session is still good
        assert r.json() == {"error": {"code": "forbidden", "message": "current password is wrong"}}
        assert (await a.get("/api/auth/me")).status_code == 200
        assert (await a2.get("/api/auth/me")).status_code == 200
        assert (await login(a2)).status_code == 200  # unchanged


@pytest.mark.parametrize("new", ["short", "x" * 1025])
async def test_change_password_has_the_signup_rules(client, engine, new):
    await add_user(engine, "alice", PW)
    await login(client)
    r = await change(client, new=new)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"
    assert new not in r.text
    assert (await login(client)).status_code == 200


async def test_change_password_needs_a_session_and_our_origin(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client() as c:
        assert (await change(c)).status_code == 401
        await login(c)
        c.headers["Origin"] = "http://evil.test"
        assert (await change(c)).status_code == 403
        c.headers["Origin"] = "http://vwk.test"
        assert (await login(c)).status_code == 200


async def test_login_racing_a_password_change_is_refused(make_client, engine, monkeypatch):
    """The old password was verified, then changed before the session was made."""
    await add_user(engine, "alice", PW)
    async with make_client() as a, make_client() as late:
        await login(a)
        real = auth_routes.verify_password

        async def verify_then_change(stored, password):
            result = await real(stored, password)
            monkeypatch.setattr(auth_routes, "verify_password", real)
            assert (await change(a)).status_code == 204
            return result

        monkeypatch.setattr(auth_routes, "verify_password", verify_then_change)
        assert (await login(late)).status_code == 401
    assert await session_count(engine) == 1


async def test_change_password_revokes_the_agent_tokens(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client() as a, make_client(origin=None) as agent:
        await login(a)
        token = (await a.post("/api/auth/tokens", json={"name": "t", "password": PW})).json()[
            "token"
        ]
        agent.headers["Authorization"] = f"Bearer {token}"
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        assert (await agent.post("/api/mcp", json=ping)).status_code == 200
        assert (await change(a, current="nope-nope")).status_code == 403
        assert (await agent.post("/api/mcp", json=ping)).status_code == 200
        assert (await change(a)).status_code == 204
        assert (await agent.post("/api/mcp", json=ping)).status_code == 401
        assert (await a.get("/api/auth/tokens")).json() == []


@pytest.mark.parametrize("new", ["change-me-too", "Password123", "alice-the-user"])
async def test_easy_passwords_are_refused(make_client, engine, new):
    await add_user(engine, "alice-the-user", PW)
    async with make_client(allow_signup=True) as c:
        await login(c, username="alice-the-user")
        assert (await change(c, new=new)).status_code == 422
        name = new.lower()[:32]
        r = await c.post("/api/auth/signup", json={"username": name, "password": name})
        assert r.status_code == 422


# --- limits ------------------------------------------------------------------------


async def test_wrong_passwords_are_limited_per_account(make_client, engine):
    """Whatever address they come from; the same for a name that doesn't exist."""
    await add_user(engine, "alice", PW)
    await add_user(engine, "bob", PW)
    async with make_client() as c:
        c.app.state.login_limit = RateLimit(rate=0.0001, burst=3)
        for _ in range(5):
            assert (await login(c)).status_code == 200  # right ones don't count
        for name in ("alice", "nobody"):
            codes = [(await login(c, name, "nope-nope")).status_code for _ in range(4)]
            assert codes == [401, 401, 401, 429]
        assert (await login(c, " ALICE ")).status_code == 429  # the same account
        assert (await login(c, "bob")).status_code == 200


async def test_failed_logins_do_not_stop_a_password_change(make_client, engine):
    """A stranger can use up an account's logins; its owner, logged in, can still act."""
    await add_user(engine, "alice", PW)
    async with make_client() as c, make_client() as stranger:
        c.app.state.login_limit = stranger.app.state.login_limit = RateLimit(rate=0.0001, burst=3)
        await login(c)
        codes = [(await login(stranger, "alice", "nope-nope")).status_code for _ in range(4)]
        assert codes[-1] == 429
        codes = [(await change(c, current="nope-nope")).status_code for _ in range(2)]
        assert codes == [403, 403]
        assert (await change(c)).status_code == 204
        codes = [(await change(c, current="nope-nope")).status_code for _ in range(2)]
        assert codes == [403, 429]  # guessing is still limited


async def test_waiting_logins_hold_no_db_connection(make_client, engine, monkeypatch):
    await add_user(engine, "alice", PW)
    release = asyncio.Event()

    async def slow(stored, password):
        await release.wait()
        return False, None

    async with make_client() as c:
        monkeypatch.setattr(auth_routes, "verify_password", slow)
        logins = [asyncio.create_task(login(c)) for _ in range(15)]  # the pool has 10
        await asyncio.sleep(0.5)
        assert (await c.get("/api/healthz")).status_code == 200
        release.set()
        assert {(await t).status_code for t in logins} == {401}


async def test_a_flood_of_hashes_is_refused(make_client, engine):
    await add_user(engine, "alice", PW)
    async with make_client() as c:
        rs = await asyncio.gather(*(login(c, f"user{i}") for i in range(60)))
    assert {r.status_code for r in rs} == {401, 503}


async def test_a_session_ends_90_days_after_the_login(client, engine):
    await add_user(engine, "alice", PW)
    await login(client)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE sessions SET created_at = now() - interval '80 days',"
                " expires_at = now() + interval '5 days'"
            )
        )
    assert (await client.get("/api/auth/me")).status_code == 200
    async with engine.connect() as conn:
        expires = (await conn.execute(text("SELECT expires_at FROM sessions"))).scalar_one()
    left = expires - datetime.now(UTC)
    assert timedelta(days=9) < left <= timedelta(days=10)
    assert "set-cookie" not in (await client.get("/api/auth/me")).headers  # no write each time
