"""Test setup: a separate database, the real app, and shoppers that connect through a real MCP client."""

import atexit
import os
import secrets

import psycopg
import pytest

# The app reads DATABASE_URL when it is imported, so point it at a fresh, temporary database first.
MAIN_DB = os.environ["DATABASE_URL"]
TEST_DB = f"twiggy_test_{secrets.token_hex(4)}"
os.environ["DATABASE_URL"] = f"{MAIN_DB.rsplit('/', 1)[0]}/{TEST_DB}"


def on_main_db(statement: str) -> None:
    with psycopg.connect(MAIN_DB, autocommit=True) as conn:
        conn.execute(statement)


on_main_db(f"create database {TEST_DB}")
atexit.register(on_main_db, f"drop database {TEST_DB} with (force)")

import httpx2  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402

from app.main import app  # noqa: E402


class Refused(Exception):
    pass


class Shopper:
    """Someone ordering through MCP with their own bearer token."""

    def __init__(self, token: str, mode: str = "auto"):
        self.token, self.mode = token, mode

    async def use(self, action):
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers=headers) as http_client:
            async with Client(streamable_http_client("http://test/mcp", http_client=http_client), mode=self.mode) as client:
                return await action(client)

    async def call(self, tool: str, **arguments) -> dict:
        result = await self.use(lambda client: client.call_tool(tool, arguments))
        if result.is_error:
            raise Refused(result.content[0].text)
        return result.structured_content

    async def refused(self, code: str, tool: str, **arguments) -> str:
        """Check that a call is refused for the expected reason."""
        with pytest.raises(Refused, match=code) as error:
            await self.call(tool, **arguments)
        return str(error.value)


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session")
async def web(anyio_backend):
    """An HTTP client for the REST API. Also starts the app, once for all tests."""
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as client:
            yield client


@pytest.fixture
def shopper(web):
    async def make(diet="nonveg", allergens=(), city="Bengaluru", budget=None, mode="auto") -> Shopper:
        profile = {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
        response = await web.post("/api/eval/token", json=profile)
        assert response.status_code == 200, response.text
        return Shopper(response.json()["token"], mode)

    return make
