"""The REST API used by the website. Like the MCP tools, each route just calls commerce.py."""

import asyncio
import json
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import auth, commerce, demo, genie
from .db import pool
from .delivery import STAGES
from .guard import Refusal, normalise_allergens
from .mcp_server import PUBLIC_URL
from .models import Allergens, Cart, Cuisine, Diet, Login, Menu, Order, Preview, Profile, SearchResult, SignUp, Usual

router = APIRouter(prefix="/api")
COOKIE = "session"
HTTPS = PUBLIC_URL.startswith("https")
STREAM_SECONDS = 240  # Vercel cuts every request after 300 seconds, but an order takes longer than that


# ---- who is calling ----

def read_token(request: Request) -> str:
    """The token from the Authorization header, or from the browser's cookie."""
    return request.headers.get("authorization", "").removeprefix("Bearer ") or request.cookies.get(COOKIE, "")


async def current_user(request: Request) -> dict:
    async with pool.connection() as conn:
        user = await auth.user_for_token(conn, read_token(request))
    if not user or user["guest_of"]:
        raise HTTPException(401, "Please log in.")
    return user


User = Annotated[dict, Depends(current_user)]


def public(user: dict) -> dict:
    return {key: user[key] for key in ("name", "email", "diet", "allergens", "city", "address", "budget", "share_code")}


def set_cookie(response: Response, token: str) -> None:
    # httponly: page scripts cannot read it. samesite: other websites cannot use it.
    response.set_cookie(COOKIE, token, max_age=60 * 86400, httponly=True, samesite="lax", secure=HTTPS)


# ---- account ----

@router.post("/signup")
async def signup(form: SignUp, response: Response):
    async with pool.connection() as conn:
        user = await auth.sign_up(conn, form)
        set_cookie(response, await auth.new_token(conn, user["id"]))
    return public(user)


@router.post("/login")
async def login(form: Login, request: Request, response: Response):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "")  # Vercel sets the header itself
    async with pool.connection() as conn:
        user = await auth.log_in(conn, form, ip)
        if user:
            set_cookie(response, await auth.new_token(conn, user["id"]))
    if not user:  # raised only here, because an error inside the block above would undo the count of wrong passwords
        raise Refusal("WRONG_LOGIN", "Wrong email or password.")
    return public(user)


@router.post("/demo")
async def demo_account(response: Response):
    """A new account for anyone who just wants to try it, with its own cart, chat and past orders."""
    user = await demo.create_demo_user(demo.ASHA)
    async with pool.connection() as conn:
        set_cookie(response, await auth.new_token(conn, user["id"], days=7))
    return public(user)


@router.post("/logout")
async def logout(request: Request, response: Response):
    async with pool.connection() as conn:
        await auth.delete_token(conn, read_token(request))
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/me")
async def me(user: User):
    return public(user)


@router.put("/me")
async def update_me(profile: Profile, user: User):
    async with pool.connection() as conn:
        return public(await auth.update_profile(conn, user, profile))


@router.post("/me/mcp-token")
async def mcp_token(user: User):
    """A bearer token to paste into Claude, Cursor or another MCP client."""
    async with pool.connection() as conn:
        return {"token": await auth.new_token(conn, user["id"])}


@router.delete("/me/mcp-token")
async def revoke_tokens(request: Request, user: User):
    """Switch off every assistant and every other device, but stay logged in here."""
    async with pool.connection() as conn:
        await auth.delete_other_tokens(conn, user["id"], read_token(request))
    return {"ok": True}


@router.post("/eval/token")
async def eval_token(profile: Profile):
    """For automated tests: a brand-new user with this profile, and a bearer token for /mcp."""
    async with pool.connection() as conn:
        user = await auth.create_user(conn, profile)
        return {"token": await auth.new_token(conn, user["id"], days=7)}


# ---- catalogue ----

@router.get("/restaurants")
async def restaurants(
    user: User, query: str | None = None, cuisine: Cuisine | None = None, veg_only: bool = False,
    max_price: int | None = None, min_rating: float | None = None, max_eta_minutes: int | None = None,
    min_spice: int | None = None, max_spice: int | None = None, sort_by: Literal["rating", "price", "eta"] = "rating",
) -> SearchResult:
    return await commerce.search_restaurants(
        user, query, cuisine, veg_only, max_price, min_rating, max_eta_minutes, min_spice, max_spice, sort_by)


@router.get("/restaurants/{restaurant_id}/menu")
async def menu(restaurant_id: str, user: User) -> Menu:
    return await commerce.get_menu(user, restaurant_id)


@router.get("/plates")
async def plates(response: Response, diet: Diet = "nonveg", allergens: str = "") -> list[dict]:
    """For the front page, so without a login: which dishes would this diet and these allergies leave?"""
    response.headers["Cache-Control"] = "public, max-age=3600, s-maxage=31536000"  # the menu only changes with a deployment
    return await commerce.kinds_of_dishes({"diet": diet, "allergens": normalise_allergens(allergens.split(","))})


# ---- cart and orders ----

class AddItem(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=1, le=100)
    replace_cart: bool = False


class SetQuantity(BaseModel):
    quantity: int = Field(ge=0, le=100)
    guest_id: str | None = Field(None, description="Only for the host of a group order: whose line this is")


class PreviewRequest(BaseModel):
    max_total: int | None = Field(None, ge=1)


class PlaceRequest(BaseModel):
    confirmation_id: str
    acknowledged_total: int | None = None


@router.get("/cart")
async def view_cart(user: User) -> Cart:
    return await commerce.view_cart(user)


@router.post("/cart/items")
async def add_item(item: AddItem, user: User) -> Cart:
    return await commerce.add_to_cart(user, item.dish_id, item.quantity, item.replace_cart)


@router.put("/cart/items/{dish_id}")
async def set_quantity(dish_id: str, body: SetQuantity, user: User) -> Cart:
    return await commerce.update_cart_item(user, dish_id, body.quantity, body.guest_id)


@router.post("/orders/preview")
async def preview(body: PreviewRequest, user: User) -> Preview:
    return await commerce.preview_order(user, body.max_total)


@router.post("/orders")
async def place(body: PlaceRequest, user: User) -> Order:
    return await commerce.place_order(user, body.confirmation_id, body.acknowledged_total)


@router.get("/orders")
async def orders(user: User) -> list[Order]:
    return await commerce.list_orders(user)


@router.get("/usual")
async def usual(user: User) -> Usual:
    return await commerce.get_usual(user)


@router.get("/orders/{order_id}")
async def track(order_id: str, user: User) -> Order:
    return await commerce.track_order(user, None if order_id == "latest" else order_id)


@router.post("/orders/{order_id}/cancel")
async def cancel(order_id: str, user: User) -> Order:
    return await commerce.cancel_order(user, order_id)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, user: User) -> StreamingResponse:
    """Pushes the order to the browser each time its status changes (server-sent events).
    Ends after STREAM_SECONDS. The browser then connects again by itself and gets the current status first."""
    await commerce.track_order(user, order_id)  # a wrong id fails here, before the stream starts

    async def stream():
        last, started = None, time.monotonic()
        while last not in ("DELIVERED", "CANCELLED") and time.monotonic() - started < STREAM_SECONDS:
            order = await commerce.track_order(user, order_id)
            if order.status != last:
                last = order.status
                yield f"data: {order.model_dump_json()}\n\n"
            age = (datetime.now(timezone.utc) - order.placed_at).total_seconds()
            next_stage = min((starts - age for _, starts in STAGES if starts > age), default=1)
            await asyncio.sleep(min(next_stage + 0.2, 5))  # at most 5 seconds, to notice a cancellation

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---- Genie ----

class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=500)


replying = set()  # keeps the running replies alive: Python may drop a task that nobody holds


@router.post("/chat")
async def chat(body: ChatMessage, request: Request, user: User) -> StreamingResponse:
    """Streams Genie's reply: text, tool calls, questions and results, as they happen."""
    events = asyncio.Queue()

    async def reply():
        try:
            async for event in genie.chat_turn(user, read_token(request), body.message):
                events.put_nowait(event)
        except Exception as error:
            while isinstance(error, ExceptionGroup):  # the MCP client wraps errors in a group
                error = error.exceptions[0]
            message = "Something went wrong. Please try again."
            if isinstance(error, Refusal):
                message = error.message
            else:
                logging.exception("chat turn failed")
            events.put_nowait({"type": "error", "message": message})
        events.put_nowait(None)

    # A task of its own, so that the reply is finished and saved even if the visitor reloads the page in the middle.
    task = asyncio.create_task(reply())
    replying.add(task)
    task.add_done_callback(replying.discard)

    async def stream():
        while event := await events.get():
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.post("/voice")
async def voice(request: Request, user: User):
    """A recording (WAV) as text. The page sends the text on to the chat."""
    wav = b""
    async for part in request.stream():
        wav += part
        if len(wav) > 1_500_000:  # 30 seconds are 1 MB
            raise HTTPException(413, "That was too long. Please say it in under 30 seconds.")
    if wav[:4] != b"RIFF":
        raise HTTPException(422, "This is not a WAV recording.")
    return {"text": await genie.hear(user, wav)}


@router.post("/chat/stop")
async def stop_chat(user: User):
    return {"text": await genie.stop(user)}


@router.get("/chat")
async def chat_history(user: User) -> list[dict]:
    return genie.as_events(await genie.load_history(user, genie.SHOW_TURNS))


@router.delete("/chat")
async def new_chat(user: User):
    async with pool.connection() as conn:
        await conn.execute("delete from messages where user_id = %s", (user["id"],))
        await conn.execute("delete from search_limits where user_id = %s", (user["id"],))  # "under 100" was part of the old chat
    return {"ok": True}


# ---- group orders ----

class Guest(BaseModel):
    name: str = Field(pattern=r"^[^\W\d_][\w .'-]{0,19}$", description="Shown to the host, so kept short and plain")
    diet: Diet = "nonveg"
    allergens: Allergens = []


@router.post("/group")
async def open_group(user: User):
    """Turn the cart into a group order that friends can join from a link."""
    cart = await commerce.view_cart(user)
    if not cart.items:
        raise Refusal("CART_EMPTY", "Add one dish first, so your friends know which restaurant it is.")
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "update users set share_code = coalesce(share_code, %s) where id = %s returning share_code",
            (secrets.token_urlsafe(8), user["id"]),
        )).fetchone()
    return {"code": row["share_code"]}


@router.delete("/group")
async def close_group(user: User):
    async with pool.connection() as conn:
        await conn.execute("update users set share_code = null where id = %s", (user["id"],))
    return {"ok": True}


async def _host(code: str) -> dict:
    async with pool.connection() as conn:
        host = await (await conn.execute("select * from users where share_code = %s", (code,))).fetchone()
    if not host:
        raise Refusal("GROUP_NOT_FOUND", "This group order is closed or the link is wrong.")
    return host


@router.get("/group/{code}")
async def group_info(code: str):
    host = await _host(code)
    return {"host": host["name"], "restaurant": (await commerce.view_cart(host)).restaurant}


@router.post("/group/{code}/join")
async def join_group(code: str, guest: Guest):
    host = await _host(code)
    profile = Profile(name=guest.name, diet=guest.diet, allergens=guest.allergens, city=host["city"], address=host["address"],
                      lat=host["lat"], lng=host["lng"])
    async with pool.connection() as conn:
        user = await auth.create_user(conn, profile, guest_of=host["id"])
        return {"token": await auth.new_token(conn, user["id"], days=1)}


async def current_guest(code: str, request: Request) -> tuple[dict, dict]:
    host = await _host(code)
    async with pool.connection() as conn:
        guest = await auth.user_for_token(conn, read_token(request))
    if not guest or guest["guest_of"] != host["id"]:
        raise HTTPException(401, "Please join the group order first.")
    return host, guest


HostAndGuest = Annotated[tuple[dict, dict], Depends(current_guest)]


@router.get("/group/{code}/menu")
async def group_menu(both: HostAndGuest):
    """The restaurant's menu checked against the guest's own diet and allergies, and the shared cart."""
    host, guest = both
    cart = await commerce.view_cart(host)
    if not cart.restaurant_id:
        raise Refusal("CART_EMPTY", "The host's cart is empty right now.")
    me = {key: guest[key] for key in ("id", "name", "diet", "allergens")}  # id: two friends may have the same name
    return {"menu": await commerce.get_menu(guest, cart.restaurant_id), "cart": cart, "me": me}


@router.put("/group/{code}/items/{dish_id}")
async def group_item(dish_id: str, body: SetQuantity, both: HostAndGuest) -> Cart:
    """Set how many of a dish this guest wants. Zero removes it."""
    host, guest = both
    try:
        return await commerce.update_cart_item(host, dish_id, body.quantity, guest=guest)
    except Refusal as refusal:
        if refusal.code != "NOT_IN_CART" or body.quantity == 0:
            raise
    return await commerce.add_to_cart(host, dish_id, body.quantity, guest=guest)
