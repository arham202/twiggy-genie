"""The one web app: REST API at /api, MCP server at /mcp, website at /."""

from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import api, db, demo
from .guard import BAD_INPUT, Refusal
from .mcp_server import mcp, mcp_app

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.setup()
    await demo.create_test_logins()
    async with mcp.session_manager.run():
        yield
    await db.pool.close()


class TidyMcpPath:
    """Answers at /mcp/ and //mcp as well. A redirect would lose the token in some clients."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].strip("/") == "mcp":
            scope["path"] = "/mcp"
        await self.app(scope, receive, send)


def keep(response: Response, browser_seconds: int = 0) -> Response:
    """Lets the network of our host (Vercel) keep a public file until the next deployment. That saves computing time,
    and the page opens at once even while this server is still waking up. The visitor's browser asks again each time."""
    response.headers["Cache-Control"] = f"public, max-age={browser_seconds}, s-maxage=31536000"
    return response


class Files(StaticFiles):
    def file_response(self, path, *args) -> Response:
        # Pictures and fonts can stay in the browser for a day. Not our code, or visitors would run an old version.
        lasting = str(path).endswith((".webp", ".woff2"))
        return keep(super().file_response(path, *args), browser_seconds=86400 if lasting else 0)


app = FastAPI(title="Twiggy", lifespan=lifespan)
app.add_middleware(TidyMcpPath)
# Lets AI assistants that run in a web page call us with a token. Browsers do not send our login
# cookie along with such calls, so no other website can act as a logged-in visitor.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(api.router)
app.mount("/static", Files(directory=STATIC), name="static")


@app.exception_handler(Refusal)
async def refused(request: Request, refusal: Refusal) -> JSONResponse:
    status = 404 if refusal.code.endswith("NOT_FOUND") else {"WRONG_LOGIN": 401, "TOO_MANY_TRIES": 429, "BAD_INPUT": 422}.get(refusal.code, 409)
    return JSONResponse({"code": refusal.code, "message": refusal.message}, status)


@app.exception_handler(psycopg.DataError)
async def cannot_be_stored(request: Request, error: psycopg.DataError) -> JSONResponse:
    """A number that is too large for the database, or a character that it cannot store."""
    return await refused(request, BAD_INPUT)


@app.get("/")
@app.get("/g/{code}")
async def website(code: str = "") -> Response:
    return keep(FileResponse(STATIC / ("group.html" if code else "index.html")))


# Last, because it catches every path that is left. It answers at /mcp.
app.mount("/", mcp_app)
