"""The one web app: REST API at /api, MCP server at /mcp, website at /."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import api, db, demo
from .guard import Refusal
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


app = FastAPI(title="Twiggy", lifespan=lifespan)
app.add_middleware(TidyMcpPath)
# Lets AI assistants that run in a web page call us with a token. Browsers do not send our login
# cookie along with such calls, so no other website can act as a logged-in visitor.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(api.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(Refusal)
async def refused(request: Request, refusal: Refusal) -> JSONResponse:
    status = 404 if refusal.code.endswith("NOT_FOUND") else 401 if refusal.code == "WRONG_LOGIN" else 409
    return JSONResponse({"code": refusal.code, "message": refusal.message}, status)


@app.get("/")
@app.get("/g/{code}")
async def website(code: str = "") -> FileResponse:
    return FileResponse(STATIC / ("group.html" if code else "index.html"))


# Last, because it catches every path that is left. It answers at /mcp.
app.mount("/", mcp_app)
