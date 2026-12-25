"""The MCP server: Twiggy's shop as tools that any AI assistant can call.

Each tool is a thin wrapper. It finds out who is calling from the bearer token, calls the matching
function in commerce.py, and turns a Refusal into an error the assistant can read.
"""

import os
import re
from typing import Annotated, Literal

import psycopg
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

from . import auth, commerce
from .db import pool
from .guard import BAD_INPUT, Refusal
from .models import AllergyList, Cart, Cuisine, Diet, Menu, Order, Preview, SavedDiet, SearchResult, Usual

# The address of this site. Vercel tells us its own, but without the https:// in front.
_vercel = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
PUBLIC_URL = os.environ.get("PUBLIC_URL") or (f"https://{_vercel}" if _vercel else "http://localhost:8000")

# Assistants we did not write (Claude, Cursor, a test script) see only this text and the tool
# descriptions, so the rules of ordering are explained here. The server enforces them either way.
INSTRUCTIONS = """\
Twiggy delivers food in 6 Indian cities. The user's diet, allergies, city and budget come from their profile, and this server enforces them.

How to order:
1. Find dishes with search_restaurants, or get_usual if the user wants "the usual".
2. add_to_cart. Use update_cart_item to change a quantity or remove a dish.
3. preview_order, then show the user the dishes, total and delivery time.
4. Stop and wait. Call place_order only after the user has clearly said yes to that preview.

If place_order answers ASK_USER, nothing was ordered. Ask the user what to do: place it anyway, make it cheaper, or cancel.
If something is not available in this city, or not safe for this user, say which of the two it is and offer something close. Never look for a way around an allergy or diet.
Offer only dishes that these tools returned. The tools also know which restaurants are open: do not guess it from the time of day.
If the user mentions an allergy, or says "no nuts", "without dairy" or "no onion", and it is missing from their profile, call add_allergy first. If they say "I'm vegetarian" and their profile says otherwise, call set_diet first. From then on code checks every dish.
Ask one short question instead of guessing when the request gives no dish, cuisine, taste or price ("something nice"), or points to something that is not there ("make it two" with an empty cart). Otherwise choose sensibly and show a preview.
"""


class DatabaseTokens(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        async with pool.connection() as conn:
            user = await auth.user_for_token(conn, token)
        if not user or user["guest_of"]:  # guests of a group order may only use the group page
            return None
        return AccessToken(token=token, client_id=str(user["id"]), scopes=[])


# What assistants call our arguments when they do not look at the schema.
OTHER_NAMES = {"qty": "quantity", "count": "quantity", "veg": "veg_only", "vegetarian": "veg_only", "max_eta": "max_eta_minutes", "eta": "max_eta_minutes",
               "price": "max_price", "budget": "max_price", "limit": "max_total", "allergies": "allergens", "allergy": "allergens", "item_id": "dish_id",
               "q": "query", "search": "query"}
# These change nothing when they are left out: we know them from the token, the profile or the dish, and a search is always short.
NOT_NEEDED = {"user_id", "city", "restaurant_id", "limit"}


class StrictServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        """The library ignores an argument that a tool does not have. So "qty": 3 added one dish, and nobody was told."""
        tool = next((tool for tool in await self.list_tools() if tool.name == name), None)
        if tool:
            known = tool.input_schema["properties"]
            for wrong in [key for key in arguments if key not in known]:
                plain = re.sub(r"([A-Z])", r"_\1", wrong).lower()  # dishId means dish_id
                right = OTHER_NAMES.get(plain, plain)
                if right not in known and plain in NOT_NEEDED:
                    arguments = {key: value for key, value in arguments.items() if key != wrong}
                    continue
                if right not in known or right in arguments:
                    raise ToolError(f"Error executing tool {name}: UNKNOWN_ARGUMENT: there is no '{wrong}'. "
                                    f"This tool takes {', '.join(known) or 'no arguments'}. Nothing was done.")
                arguments = {right if key == wrong else key: value for key, value in arguments.items()}
        return await super().call_tool(name, arguments, context)


mcp = StrictServer(
    "Twiggy",
    instructions=INSTRUCTIONS,
    token_verifier=DatabaseTokens(),
    # No resource_server_url: it would announce a sign-in service (OAuth) that we do not have. Our tokens are copied from the website.
    auth=AuthSettings(issuer_url=PUBLIC_URL, resource_server_url=None),
)


async def _call(function, **arguments):
    """Run a shop function as the user who owns the bearer token."""
    async with pool.connection() as conn:
        user = await (await conn.execute("select * from users where id = %s", (get_access_token().client_id,))).fetchone()
    try:
        return await function(user, **arguments)
    except Refusal as refusal:
        raise ToolError(str(refusal)) from None
    except psycopg.DataError:
        raise ToolError(str(BAD_INPUT)) from None


READS = ToolAnnotations(read_only_hint=True)
CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=False)
IMPORTANT = ToolAnnotations(read_only_hint=False, destructive_hint=True)  # clients should ask the user first

DishId = Annotated[str, Field(description="Dish id, such as D0001")]
OrderId = Annotated[str, Field(description="Order id, such as ord_1a2b3c4d5e")]


@mcp.tool(annotations=READS)
async def search_restaurants(
    query: Annotated[str | None, Field(description="Words from a dish or restaurant name, such as 'paneer biryani'. Leave out to browse. Do not put tastes, prices, diets or things to avoid here.")] = None,
    cuisine: Annotated[Cuisine | None, Field(description="Only this cuisine. Use Desserts for sweets and Healthy for light meals.")] = None,
    veg_only: Annotated[bool, Field(description="Only vegetarian dishes. The user's own diet is always applied anyway.")] = False,
    max_price: Annotated[int | None, Field(ge=1, description="Highest price of one dish, in rupees")] = None,
    min_rating: Annotated[float | None, Field(ge=0, le=5, description="Lowest restaurant rating")] = None,
    max_eta_minutes: Annotated[int | None, Field(ge=1, description="Longest delivery time in minutes")] = None,
    min_spice: Annotated[int | None, Field(ge=0, le=5, description="Use 3 or more for 'spicy'")] = None,
    max_spice: Annotated[int | None, Field(ge=0, le=5, description="Use 1 for 'mild' or 'not spicy'")] = None,
    sort_by: Annotated[Literal["rating", "price", "eta"], Field(description="rating = best restaurant first, price = cheapest first, eta = fastest first")] = "rating",
) -> SearchResult:
    """Find open restaurants in the user's city, with matching dishes that are safe for them.
    Dishes that break the user's diet or allergies are already left out. Read `note` first."""
    if max_price:
        await _call(commerce.remember_limit, max_price=max_price)
    return await _call(
        commerce.search_restaurants, query=query, cuisine=cuisine, veg_only=veg_only, max_price=max_price,
        min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice, sort_by=sort_by,
    )


@mcp.tool(annotations=READS)
async def get_menu(restaurant_id: Annotated[str, Field(description="Restaurant id, such as R001")]) -> Menu:
    """The full menu of one restaurant. Dishes with allowed=false must not be suggested to this user."""
    return await _call(commerce.get_menu, restaurant_id=restaurant_id)


@mcp.tool(annotations=CHANGES)
async def add_to_cart(
    dish_id: DishId,
    quantity: Annotated[int, Field(ge=1, le=100, description="How many to add to what is already in the cart")] = 1,
    replace_cart: Annotated[bool, Field(description="Empty the cart first. Only when the user agreed to switch restaurant.")] = False,
) -> Cart:
    """Add a dish to the cart. Refuses dishes that break the user's allergies or diet, and closed restaurants.
    When the cart is complete, call preview_order before you ask the user for a yes."""
    return await _call(commerce.add_to_cart, dish_id=dish_id, quantity=quantity, replace_cart=replace_cart)


@mcp.tool(annotations=CHANGES)
async def update_cart_item(
    dish_id: DishId,
    quantity: Annotated[int, Field(ge=0, le=100, description="The new quantity. 0 removes the dish.")],
    guest_id: Annotated[str | None, Field(description="Only to change what a friend added to this user's group order: the guest_id of that line")] = None,
) -> Cart:
    """Set the exact quantity of a dish in the cart, for requests like "make it two" or "remove the rice"."""
    return await _call(commerce.update_cart_item, dish_id=dish_id, quantity=quantity, guest_id=guest_id)


@mcp.tool(annotations=READS)
async def view_cart() -> Cart:
    """What is in the cart now, with the total and delivery time."""
    return await _call(commerce.view_cart)


@mcp.tool(annotations=CHANGES)
async def preview_order(
    max_total: Annotated[int | None, Field(ge=1, description="The spending limit, if the user named one for this order ('under 300'). Keep passing the same number, and never raise it to fit the cart: only the user can. Without it, the max_price of your searches is checked instead.")] = None,
) -> Preview:
    """Check the cart and get a confirmation_id. This does not order anything.
    Show the user the dishes, total and delivery time, then wait for a clear yes."""
    return await _call(commerce.preview_order, max_total=max_total or await _call(commerce.remembered_limit))


@mcp.tool(annotations=IMPORTANT)
async def place_order(
    confirmation_id: Annotated[str, Field(description="From preview_order. Works once, for 10 minutes, for exactly that cart.")],
    acknowledged_total: Annotated[int | None, Field(description="Only after an ASK_USER answer: the total the user agreed to when you asked them again.")] = None,
) -> Order:
    """Place the order. Only after the user said yes to the preview.
    An ASK_USER answer means nothing was ordered and the user has to decide what to do."""
    return await _call(commerce.place_order, confirmation_id=confirmation_id, acknowledged_total=acknowledged_total)


@mcp.tool(annotations=READS)
async def track_order(order_id: Annotated[str | None, Field(description="Leave out for the latest order")] = None) -> Order:
    """Where an order is now: PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED or CANCELLED."""
    return await _call(commerce.track_order, order_id=order_id)


@mcp.tool(annotations=IMPORTANT)
async def cancel_order(order_id: OrderId) -> Order:
    """Cancel an order. Possible until the kitchen starts preparing it."""
    return await _call(commerce.cancel_order, order_id=order_id)


@mcp.tool(annotations=READS)
async def get_usual(
    restaurant: Annotated[str | None, Field(description="Part of a restaurant name, for 'my usual from Dosa Junction'")] = None,
) -> Usual:
    """The dishes this user orders most often, from their past orders."""
    return await _call(commerce.get_usual, restaurant=restaurant)


@mcp.tool(annotations=CHANGES)
async def add_allergy(
    allergens: Annotated[list[str], Field(min_length=1, description="Such as ['peanut'] or ['milk', 'eggs']")],
) -> AllergyList:
    """Save an allergy, so that code checks every dish from now on. Also when the user only says "no nuts", "without dairy"
    or "no onion". Allergies can only be removed on the website."""
    return await _call(commerce.add_allergy, allergens=allergens)


@mcp.tool(annotations=CHANGES)
async def set_diet(diet: Annotated[Diet, Field(description="veg, jain, eggetarian (no meat or fish) or nonveg")]) -> SavedDiet:
    """Save the user's own diet when they mention it, such as "I'm vegetarian". Not for the diet of a friend.
    It can only become stricter here. Anything else is changed on the website."""
    return await _call(commerce.set_diet, diet=diet)


# stateless_http: no session is kept in memory, so it works on serverless hosting.
# The host check protects servers that trust anyone on localhost; every request here needs a token instead.
mcp_app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
