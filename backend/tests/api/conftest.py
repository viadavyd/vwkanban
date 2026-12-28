import pytest
from sqlalchemy import text

from tests.api.helpers import add_user
from tests.api.ops_helpers import PW, login_as


@pytest.fixture(autouse=True)
async def clean_db(engine):
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, boards CASCADE"))


@pytest.fixture
async def mcp_agent(engine, make_client):
    """A client with a valid agent token (user "agent-owner") and no session."""
    await add_user(engine, "agent-owner", PW)
    async with make_client() as c, make_client(origin=None) as agent:
        await login_as(c, "agent-owner")
        r = await c.post("/api/auth/tokens", json={"name": "t", "password": PW})
        agent.headers["Authorization"] = f"Bearer {r.json()['token']}"
        yield agent
