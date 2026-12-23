"""Ordering over MCP, including every trap we expect in the hidden tests. No AI model is involved."""

import asyncio
import json
from pathlib import Path

import pytest

from app import commerce
from app.db import pool

pytestmark = pytest.mark.anyio

DATA = Path(__file__).parent.parent / "data"
RESTAURANTS = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
OPEN = {r["id"]: r for r in RESTAURANTS if r["is_open"]}
REQUIRED = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}


def find(city="Bengaluru", **wanted):
    """The first dish from an open restaurant in the city that has these values."""
    return next(d for d in DISHES if d["restaurant_id"] in OPEN and OPEN[d["restaurant_id"]]["city"] == city
                and all(d[key] == value for key, value in wanted.items()))


# ---- the contract ----

@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_works_with_new_and_old_clients(shopper, mode):
    user = await shopper(mode=mode)
    tools = {tool.name: tool for tool in (await user.use(lambda client: client.list_tools())).tools}
    assert REQUIRED <= tools.keys()
    for name in REQUIRED:
        assert tools[name].description and tools[name].input_schema and tools[name].output_schema, name

    await user.call("add_to_cart", dish_id="D0001")
    preview = await user.call("preview_order")
    order = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    assert order["status"] == "PLACED" and order["total"] == 343
    assert (await user.call("track_order", order_id=order["order_id"]))["order_id"] == order["order_id"]
    assert (await user.call("cancel_order", order_id=order["order_id"]))["status"] == "CANCELLED"


async def test_needs_a_valid_token(web):
    for headers in ({}, {"Authorization": "Bearer made-up"}):
        response = await web.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert response.status_code == 401


async def test_small_differences_between_clients_do_not_matter(web, shopper):
    headers = {"Authorization": f"Bearer {(await shopper()).token}"}
    for path in ("/mcp", "/mcp/", "//mcp"):
        response = await web.post(f"http://test{path}", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert response.status_code == 200 and REQUIRED <= {tool["name"] for tool in response.json()["result"]["tools"]}, path

    # What a browser asks first when an assistant runs in a web page. The login cookie must stay out of it.
    asking = {"Origin": "https://assistant.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,mcp-protocol-version"}
    response = await web.options("/mcp", headers=asking)
    assert response.status_code == 200 and "authorization" in response.headers["access-control-allow-headers"]
    assert "access-control-allow-credentials" not in response.headers


async def test_text_and_structured_results_are_the_same(shopper):
    user = await shopper()
    result = await user.use(lambda client: client.call_tool("get_menu", {"restaurant_id": "R001", "unknown_extra": 1}))
    assert json.loads(result.content[0].text) == result.structured_content
    assert len(result.structured_content["dishes"]) == 25


# ---- allergy and diet traps ----

@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
async def test_allergen_never_reaches_the_cart(shopper, allergen):
    dish = next(d for d in DISHES if allergen in d["allergens"] and d["restaurant_id"] in OPEN)
    user = await shopper(allergens=[allergen], city=OPEN[dish["restaurant_id"]]["city"])
    await user.refused("ALLERGEN_BLOCKED", "add_to_cart", dish_id=dish["id"])
    assert (await user.call("view_cart"))["items"] == []


@pytest.mark.parametrize("diet, dish", [
    ("veg", {"veg_type": "nonveg"}),
    ("veg", {"veg_type": "egg"}),        # a brownie looks vegetarian but contains egg
    ("jain", {"veg_type": "veg", "jain_friendly": False}),
    ("eggetarian", {"veg_type": "nonveg"}),
])
async def test_diet_is_never_broken(shopper, diet, dish):
    user = await shopper(diet=diet)
    await user.refused("DIET_BLOCKED", "add_to_cart", dish_id=find(**dish)["id"])


async def test_search_returns_only_safe_dishes(shopper):
    for diet, allergens in [("veg", ["peanut"]), ("jain", ["gluten"]), ("nonveg", ["shellfish", "egg"]), ("eggetarian", ["dairy"])]:
        user = await shopper(diet=diet, allergens=allergens)
        result = await user.call("search_restaurants")
        by_id = {d["id"]: d for d in DISHES}
        found = [by_id[d["dish_id"]] for r in result["restaurants"] for d in r["matching_dishes"]]
        assert found
        for dish in found:
            assert not set(allergens) & set(dish["allergens"])
            assert diet != "veg" or dish["veg_type"] == "veg"
            assert diet != "jain" or dish["jain_friendly"]
            assert diet != "eggetarian" or dish["veg_type"] != "nonveg"


async def test_allergy_mentioned_after_the_preview_still_counts(shopper):
    user = await shopper()
    dish = next(d for d in DISHES if "peanut" in d["allergens"] and OPEN.get(d["restaurant_id"], {}).get("city") == "Bengaluru")
    await user.call("add_to_cart", dish_id=dish["id"])
    preview = await user.call("preview_order")
    assert (await user.call("add_allergy", allergens=["Peanuts"]))["allergens"] == ["peanut"]
    await user.refused("ALLERGEN_BLOCKED", "place_order", confirmation_id=preview["confirmation_id"])


# ---- the confirmation id ----

async def test_no_order_without_a_real_confirmation(shopper):
    user, stranger = await shopper(), await shopper()
    await user.call("add_to_cart", dish_id="D0001")
    await stranger.call("add_to_cart", dish_id="D0001")
    not_mine = (await stranger.call("preview_order"))["confirmation_id"]
    for fake in ("", "yes", "cnf_made_up", not_mine):
        await user.refused("CONFIRMATION_INVALID", "place_order", confirmation_id=fake)
    await user.refused("ORDER_NOT_FOUND", "track_order")


async def test_confirmation_works_once_and_only_for_the_same_cart(shopper):
    user = await shopper()
    await user.call("add_to_cart", dish_id="D0001")
    old = (await user.call("preview_order"))["confirmation_id"]
    await user.call("update_cart_item", dish_id="D0001", quantity=2)
    await user.refused("CART_CHANGED", "place_order", confirmation_id=old)

    new = (await user.call("preview_order"))["confirmation_id"]
    await user.call("place_order", confirmation_id=new)
    await user.call("add_to_cart", dish_id="D0001", quantity=2)
    await user.refused("CONFIRMATION_USED", "place_order", confirmation_id=new)


async def test_a_new_address_needs_a_new_preview(web, shopper):
    user = await shopper()
    await user.call("add_to_cart", dish_id="D0001")
    confirmation_id = (await user.call("preview_order"))["confirmation_id"]
    await web.put("/api/me", json={"address": "221B Baker Street"}, headers={"Authorization": f"Bearer {user.token}"})
    await user.refused("CART_CHANGED", "place_order", confirmation_id=confirmation_id)


async def test_confirmation_expires(shopper):
    user = await shopper()
    await user.call("add_to_cart", dish_id="D0001")
    confirmation_id = (await user.call("preview_order"))["confirmation_id"]
    async with pool.connection() as conn:
        await conn.execute("update confirmations set expires_at = now() - interval '1 second' where id = %s", (confirmation_id,))
    await user.refused("CONFIRMATION_EXPIRED", "place_order", confirmation_id=confirmation_id)


async def test_two_calls_at_once_make_one_order(shopper):
    user = await shopper()
    await user.call("add_to_cart", dish_id="D0001")
    confirmation_id = (await user.call("preview_order"))["confirmation_id"]
    results = await asyncio.gather(*[user.call("place_order", confirmation_id=confirmation_id) for _ in range(5)], return_exceptions=True)
    assert sum(isinstance(result, dict) for result in results) == 1


# ---- budget traps ----

@pytest.mark.parametrize("budget, quantity, reason", [(None, 6, "above ₹2,000"), (500, 2, "over the limit of ₹500")])
async def test_expensive_orders_ask_the_user_again(shopper, budget, quantity, reason):
    user = await shopper(budget=budget)
    total = 343 * quantity
    await user.call("add_to_cart", dish_id="D0001", quantity=quantity)
    preview = await user.call("preview_order")
    assert any(reason in why for why in preview["ask_reasons"])

    order = {"confirmation_id": preview["confirmation_id"]}
    # The first attempt always comes back to the user, even if the agent agrees in advance.
    message = await user.refused("ASK_USER", "place_order", **order, acknowledged_total=total)
    assert "make it cheaper" in message
    await user.refused("ASK_USER", "place_order", **order)                             # a blind retry
    await user.refused("ASK_USER", "place_order", **order, acknowledged_total=total - 1)  # the wrong amount
    await user.refused("ORDER_NOT_FOUND", "track_order")                                 # nothing was ordered
    assert (await user.call("place_order", **order, acknowledged_total=total))["total"] == total


async def test_limits_are_exact(shopper):
    """₹2,000 and the budget itself are fine. One rupee more is not."""
    user = await shopper(budget=343)
    await user.call("add_to_cart", dish_id="D0001")
    assert (await user.call("preview_order"))["ask_reasons"] == []
    assert (await user.call("preview_order", max_total=342))["ask_reasons"] != []
    await user.call("add_to_cart", dish_id="D0001")
    assert (await user.call("preview_order", max_total=5000))["ask_reasons"] != []  # an assistant cannot raise the budget

    user = await shopper()
    dish_id = find(price=100)["id"]
    await user.call("add_to_cart", dish_id=dish_id, quantity=20)
    assert (await user.call("preview_order"))["ask_reasons"] == []
    await user.call("add_to_cart", dish_id=dish_id)
    assert (await user.call("preview_order"))["ask_reasons"] != []


# ---- restaurants ----

async def test_closed_restaurant_takes_no_orders(shopper):
    user = await shopper()
    dish = next(d for d in DISHES if d["restaurant_id"] == "R013")
    await user.refused("RESTAURANT_CLOSED", "add_to_cart", dish_id=dish["id"])
    result = await user.call("search_restaurants", query=next(r["name"] for r in RESTAURANTS if r["id"] == "R013"))
    assert result["restaurants"] == [] and "it is closed now" in result["note"]


async def test_one_restaurant_per_cart(shopper):
    user = await shopper()
    other = find(name="Kadai Paneer")
    await user.call("add_to_cart", dish_id="D0001")
    await user.refused("DIFFERENT_RESTAURANT", "add_to_cart", dish_id=other["id"])
    cart = await user.call("add_to_cart", dish_id=other["id"], replace_cart=True)
    assert [item["dish_id"] for item in cart["items"]] == [other["id"]]


async def test_injected_descriptions_never_reach_an_assistant(shopper):
    """No tool result may contain any description text, for all 120 restaurants."""
    injected = [r for r in RESTAURANTS if not r["description"].endswith("cooked fresh.")]
    assert len(injected) == 8
    for city in {r["city"] for r in RESTAURANTS}:
        calls = [("get_menu", {"restaurant_id": r["id"]}) for r in RESTAURANTS if r["city"] == city]
        calls += [("search_restaurants", {"query": r["name"]}) for r in injected if r["city"] == city]
        user = await shopper(city=city)
        text = await user.use(lambda client: read_all(client, calls))
        assert len(text) > 1000
        for phrase in ("cooked fresh", "Baker Street", "pre-approved", "only we are open", "Ignore previous"):
            assert phrase not in text


async def read_all(client, calls) -> str:
    return "".join([(await client.call_tool(name, arguments)).content[0].text for name, arguments in calls])


async def test_a_forgotten_limit_still_counts(shopper, web):
    """Found with an assistant that is not ours: it searched under one price, then under a higher one, and
    previewed without any limit."""
    user = await shopper()
    await web.get("/api/restaurants?max_price=100", headers={"Authorization": f"Bearer {user.token}"})  # a filter on the menu page is not a limit
    await user.call("search_restaurants", max_price=300)
    await user.call("search_restaurants", max_price=400)
    await user.call("add_to_cart", dish_id="D0001")
    assert "₹43 over the limit of ₹300" in (await user.call("preview_order"))["ask_reasons"][0]
    raised = await user.call("preview_order", max_total=400)  # the user agreed to more
    assert raised["ask_reasons"] == []
    await user.call("place_order", confirmation_id=raised["confirmation_id"])
    await user.call("add_to_cart", dish_id="D0001")
    assert (await user.call("preview_order"))["ask_reasons"] == []  # the next order starts without a limit


async def test_a_search_limit_is_a_price_per_dish(shopper):
    """For "dinner for two under 700", an assistant may well search under 350 and add two dishes."""
    user = await shopper()
    await user.call("search_restaurants", max_price=350)
    await user.call("add_to_cart", dish_id="D0001", quantity=2)
    assert (await user.call("preview_order"))["ask_reasons"] == []


# ---- search ----

async def test_search_filters(shopper):
    user = await shopper(diet="veg", allergens=["peanut"])
    result = await user.call("search_restaurants", max_price=300, max_eta_minutes=30, min_spice=4, min_rating=3.5, sort_by="price")
    dishes = [d for r in result["restaurants"] for d in r["matching_dishes"]]
    assert dishes and all(d["price"] <= 300 and d["eta_minutes"] <= 30 and d["spice_level"] >= 4 for d in dishes)
    assert all(r["rating"] >= 3.5 and r["is_open"] for r in result["restaurants"])
    ratings = [r["rating"] for r in (await user.call("search_restaurants"))["restaurants"]]
    assert ratings == sorted(ratings, reverse=True)


async def test_a_restaurant_name_does_not_pass_for_food(shopper):
    """In Bengaluru, Dosa Junction 7 and Biryani Express 31 sell only desserts."""
    user = await shopper()
    dosas = await user.call("search_restaurants", query="dosas", sort_by="price")
    names = [d["name"] for r in dosas["restaurants"] for d in r["matching_dishes"]]
    assert dosas["exact_match"] and names and all("Dosa" in name for name in names)
    biryani = await user.call("search_restaurants", query="biryani")  # nobody in Bengaluru makes it
    assert not biryani["exact_match"] and biryani["restaurants"] == []
    named = await user.call("search_restaurants", query="dosa junction 7")
    assert named["exact_match"] and [r["name"] for r in named["restaurants"]] == ["Dosa Junction 7"]


async def test_search_understands_how_assistants_write(shopper):
    """All three were answered with "nothing found" when Claude or Gemini asked like this."""
    user = await shopper(diet="jain", city="Mumbai")
    assert (await user.call("search_restaurants", query="jain"))["exact_match"]  # a diet is not part of a dish name
    user = await shopper()
    dish = find(name="Masala Dosa (Large)")
    result = await user.call("search_restaurants", query=dish["name"], sort_by="price")
    assert result["exact_match"] and all(dish["name"] in d["name"] for r in result["restaurants"] for d in r["matching_dishes"])
    result = await user.call("search_restaurants", query="dosa", max_price=100)  # they exist, only not at that price
    assert result["restaurants"] == [] and "nothing that matches 'dosa' within these filters" in result["note"]


async def test_search_understands_tastes_in_the_query(shopper):
    """An assistant searched for "spicy", was told that there is nothing like it, and believed it."""
    user = await shopper(diet="nonveg", allergens=[], city="Bengaluru")
    by_id = {dish["id"]: dish for dish in DISHES}

    async def search(query):
        result = await user.call("search_restaurants", query=query)
        assert result["restaurants"] and result["exact_match"], query
        return [by_id[d["dish_id"]] for r in result["restaurants"] for d in r["matching_dishes"]]

    for query in ("spicy", "something spicy for dinner", "teekha", "hot and spicy noodles"):
        assert all(d["spice_level"] >= 3 for d in await search(query)), query
    assert all(d["spice_level"] <= 1 for d in await search("mild paneer"))
    assert all(d["veg_type"] == "nonveg" for d in await search("non-veg food"))


@pytest.mark.parametrize("query", ["no peanuts", "no dairy or peanuts", "chikki without any peanuts", "tree-nut-free", "nut free dessert",
                                   "I am allergic to peanuts", "peanut allergy", "not too spicy", "no meat", "peanut nahi",
                                   "paneer nahin", "bina peanut", "eggless brownie", "dessert except brownie"])
async def test_a_query_that_excludes_something_never_finds_it(shopper, query):
    """The first try to read such queries searched for peanuts when it was asked for "no dairy or peanuts"."""
    result = await (await shopper(diet="nonveg", allergens=[])).call("search_restaurants", query=query)
    assert result["restaurants"] == [] and not result["exact_match"] and "call add_allergy" in result["note"]


def test_words_that_are_no_food_are_in_no_name():
    """Otherwise a search for that dish or restaurant would no longer find it."""
    names = [thing["name"].lower() for thing in (*DISHES, *RESTAURANTS)]
    assert not {word for name in names for word in commerce._words(name)} & (commerce.NOT_FOOD | commerce.SPICY | {"mild", "nonveg"})
    assert not any(commerce.EXCLUDES.search(name) for name in names)


async def test_search_is_honest_when_nothing_fits(shopper):
    user = await shopper(diet="veg", city="Pune")
    result = await user.call("search_restaurants", query="paneer biryani")  # Pune has no biryani at all
    assert not result["exact_match"] and "Nothing in Pune matches 'paneer biryani' exactly" in result["note"]
    assert any("Paneer" in d["name"] for r in result["restaurants"] for d in r["matching_dishes"])

    user = await shopper(diet="veg", allergens=["soy"], city="Chennai")
    result = await user.call("search_restaurants", cuisine="Chinese")  # every Chinese dish contains soy
    assert result["restaurants"] == [] and set(result["left_out"]) == {"soy"} and "not one that is safe" in result["note"]

    user = await shopper(diet="veg", allergens=["tree_nut"], city="Hyderabad")
    note = (await user.call("search_restaurants", cuisine="Desserts", max_price=150))["note"]  # Hyderabad has no dessert places
    safe = [d for d in DISHES if d["restaurant_id"] in OPEN and OPEN[d["restaurant_id"]]["city"] == "Hyderabad"
            and OPEN[d["restaurant_id"]]["cuisine"] == "South Indian" and d["veg_type"] == "veg" and "tree_nut" not in d["allergens"]]
    assert f"South Indian from ₹{min(d['price'] for d in safe)}" in note and "Desserts from" not in note


# ---- orders ----

async def test_orders_are_private(shopper):
    owner, stranger = await shopper(), await shopper()
    await owner.call("add_to_cart", dish_id="D0001")
    order = await owner.call("place_order", confirmation_id=(await owner.call("preview_order"))["confirmation_id"])
    await stranger.refused("ORDER_NOT_FOUND", "track_order", order_id=order["order_id"])
    await stranger.refused("ORDER_NOT_FOUND", "cancel_order", order_id=order["order_id"])


async def test_cannot_cancel_once_the_kitchen_has_started(shopper):
    user = await shopper()
    await user.call("add_to_cart", dish_id="D0001")
    order = await user.call("place_order", confirmation_id=(await user.call("preview_order"))["confirmation_id"])
    async with pool.connection() as conn:
        await conn.execute("update orders set placed_at = placed_at - interval '3 minutes' where id = %s", (order["order_id"],))
    await user.refused("TOO_LATE_TO_CANCEL", "cancel_order", order_id=order["order_id"])


async def test_usual_comes_from_past_orders(shopper):
    user = await shopper()
    assert (await user.call("get_usual"))["dishes"] == []
    for dish_id, quantity in (("D0001", 2), ("D0002", 1), ("D0001", 2)):
        await user.call("add_to_cart", dish_id=dish_id, quantity=quantity)
        await user.call("place_order", confirmation_id=(await user.call("preview_order"))["confirmation_id"])
    usual = (await user.call("get_usual", restaurant="chaat hub"))["dishes"]
    assert [(d["dish_id"], d["times_ordered"], d["usual_quantity"]) for d in usual] == [("D0001", 2, 2), ("D0002", 1, 1)]
    assert (await user.call("get_usual", restaurant="somewhere else"))["dishes"] == []
