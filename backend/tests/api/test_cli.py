import os
import subprocess
import sys

from sqlalchemy import text

from tests.api.helpers import add_board, add_user
from tests.conftest import BACKEND_DIR


def vwk(database_url: str, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "vwkanban.cli", *args],
        cwd=BACKEND_DIR,
        env={**os.environ, "DATABASE_URL": database_url},
        input=stdin,
        capture_output=True,
        text=True,
    )


async def test_user_create_passwd_list(database_url, engine, make_client):
    r = vwk(database_url, "user", "create", "Bob", "--password-stdin", stdin="first-pass\n")
    assert r.returncode == 0, r.stderr
    assert "created user bob" in r.stdout

    async with engine.connect() as conn:
        h = (await conn.execute(text("SELECT password_hash FROM users"))).scalar_one()
    assert h.startswith("$argon2id$")

    dup = vwk(database_url, "user", "create", "bob", "--password-stdin", stdin="first-pass\n")
    assert dup.returncode == 1
    assert "already exists" in dup.stderr

    async with make_client() as c:
        login = {"username": "bob", "password": "first-pass"}
        assert (await c.post("/api/auth/login", json=login)).status_code == 200
        r = vwk(database_url, "user", "passwd", "bob", "--password-stdin", stdin="second-pass\n")
        assert r.returncode == 0, r.stderr
        assert (await c.get("/api/auth/me")).status_code == 401  # sessions were dropped
        assert (await c.post("/api/auth/login", json=login)).status_code == 401
        login["password"] = "second-pass"
        assert (await c.post("/api/auth/login", json=login)).status_code == 200

    r = vwk(database_url, "user", "list")
    assert r.returncode == 0
    assert r.stdout.startswith("bob\t")


def test_user_create_rejects_bad_input(database_url):
    r = vwk(database_url, "user", "create", "x", "--password-stdin", stdin="long-enough\n")
    assert r.returncode == 1
    assert "username" in r.stderr
    r = vwk(database_url, "user", "create", "carol", "--password-stdin", stdin="short\n")
    assert r.returncode == 1
    assert "password" in r.stderr
    r = vwk(database_url, "user", "passwd", "nobody", "--password-stdin", stdin="long-enough\n")
    assert r.returncode == 1


async def test_token_create_list_revoke(database_url, engine, make_client):
    from tests.api.helpers import add_user

    await add_user(engine, "alice", "s3cret-pass")
    r = vwk(database_url, "token", "create", "alice", "ci bot")
    assert r.returncode == 0, r.stderr
    token = r.stdout.strip()
    assert token.startswith("vwk_")

    async with make_client(origin=None) as agent:
        agent.headers["Authorization"] = f"Bearer {token}"
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        assert (await agent.post("/api/mcp", json=ping)).status_code == 200

        listed = vwk(database_url, "token", "list", "alice").stdout.splitlines()
        assert len(listed) == 1 and "\tci bot\t" in listed[0]
        token_id = listed[0].split("\t")[0]
        assert vwk(database_url, "token", "revoke", "bob", token_id).returncode == 1
        assert vwk(database_url, "token", "revoke", "alice", token_id).returncode == 0
        assert (await agent.post("/api/mcp", json=ping)).status_code == 401


async def test_escape_sequences_in_titles_dont_reach_the_terminal(database_url, engine):
    uid = await add_user(engine, "alice", "s3cret-pass")
    await add_board(engine, uid, "\x1b[2Jowned\x9b1m")
    r = vwk(database_url, "board", "list")
    assert r.returncode == 0
    assert "owned" in r.stdout
    assert "\x1b" not in r.stdout and "\x9b" not in r.stdout


async def test_passwd_revokes_the_agent_tokens(database_url, engine):
    await add_user(engine, "alice", "s3cret-pass")
    assert vwk(database_url, "token", "create", "alice", "laptop").returncode == 0
    r = vwk(database_url, "user", "passwd", "alice", "--password-stdin", stdin="n3w-s3cret\n")
    assert r.returncode == 0 and "tokens" in r.stdout
    assert vwk(database_url, "token", "list", "alice").stdout == ""
