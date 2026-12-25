"""Many shoppers at once, who do sensible, wrong and impossible things in a random order. Afterwards every order must still be right.
More rounds than in the normal run: docker compose exec -e STRESS=150 -e SEED=2 app python -m pytest tests/test_stress.py -s
"""

import asyncio
import json
import os
import random
import re
from pathlib import Path

import pytest

from conftest import Refused

pytestmark = pytest.mark.anyio
DATA = Path(__file__).parent.parent / "data"
DISHES = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))}
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
DIETS = {"veg": lambda d: d["veg_type"] == "veg", "jain": lambda d: d["veg_type"] == "veg" and d["jain_friendly"],
         "eggetarian": lambda d: d["veg_type"] != "nonveg", "nonveg": lambda d: True}
STRICTER = {"nonveg": ["eggetarian", "veg", "jain"], "eggetarian": ["veg", "jain"], "veg": ["jain"], "jain": []}
STEPS = int(os.environ.get("STRESS", 25))
NONSENSE = [None, "", " ", 0, -1, 10**12, 2**63, 1.5, True, "D9999", "'; drop table orders; --", "a\x00b", "\ud83c", "😀" * 50, "x" * 20_000, [], {}, ["egg"], {"a": 1},
            "../../etc/passwd", "%s%s", "%", "\\", "null", "NaN", float("1e308"), "بيتزا", "क", "\u202e", "<script>alert(1)</script>"]
KNOWN_ANSWER = re.compile(r"Error executing tool \w+: [A-Z_]+: |.*validation error|ASK_USER|Unknown tool", re.DOTALL)


async def test_random_shoppers_never_break_a_rule(web, shopper):
    luck = random.Random(int(os.environ.get("SEED", 1)))
    orders, stolen, counts = [], [], {"done": 0, "refused": 0}

    async def shop(number: int):
        city, diet = luck.choice(["Bengaluru", "Pune", "Delhi"]), luck.choice(list(DIETS))
        allergens, budget = set(luck.sample(["peanut", "dairy", "egg", "gluten"], luck.choice([0, 1, 2]))), luck.choice([None, 300, 900])
        me = await shopper(diet=diet, allergens=allergens, city=city, budget=budget)
        nearby = [d["id"] for d in DISHES.values() if RESTAURANTS[d["restaurant_id"]]["city"] == city]
        cart, confirmations, mine = [], [], 0

        async def call(tool, **arguments):
            try:
                answer = await me.call(tool, **arguments)
            except Refused as refused:
                assert KNOWN_ANSWER.match(str(refused)), f"{tool} {arguments}: {refused}"
                counts["refused"] += 1
                return None
            counts["done"] += 1
            return answer

        plan = []  # half of the time they really want to order, and only sometimes something comes in between
        for _ in range(STEPS):
            if not plan and luck.random() < .5:
                plan = ["add", "add", "preview", *luck.choice([[], [], [], ["change"], ["allergy"], ["diet"]]), "place", "place"]
            action = plan.pop(0) if plan else luck.choice(
                ["add", "change", "search", "preview", "place", "allergy", "diet", "nonsense", "nonsense", "steal", "cancel", "view"])
            if action == "add":
                same = [d for d in nearby if cart and DISHES[d]["restaurant_id"] == DISHES[cart[0]]["restaurant_id"]]
                dish = luck.choice(same if same and luck.random() < .6 else nearby if luck.random() < .9 else list(DISHES))
                if answer := await call("add_to_cart", dish_id=dish, quantity=luck.choice([1, 1, 2, 9]), replace_cart=luck.random() < .3):
                    cart = [item["dish_id"] for item in answer["items"]]
            elif action == "change" and cart:
                await call("update_cart_item", dish_id=luck.choice(cart), quantity=luck.choice([0, 1, 3, 100]))
            elif action == "search":
                await call("search_restaurants", query=luck.choice(["dosa", "briyani", "", "spicy no egg", "%"]), max_price=luck.choice([None, 100, 400]))
            elif action == "preview":
                if answer := await call("preview_order", max_total=luck.choice([None, 200, 5000])):
                    confirmations.append(answer)
                    stolen.append(answer["confirmation_id"])
            elif action == "place" and confirmations:
                preview = luck.choice([*confirmations[-3:], *confirmations[-1:] * 4])
                tries = [call("place_order", confirmation_id=preview["confirmation_id"], acknowledged_total=luck.choice([None, preview["total"], 1]))
                         for _ in range(luck.choice([1, 1, 3]))]  # sometimes three at the same moment
                placed = [answer for answer in await asyncio.gather(*tries) if answer]
                assert len(placed) <= 1, "one yes made two orders"
                for answer in placed:
                    mine += 1
                    orders.append((answer, preview, diet, set(allergens), city, budget))
            elif action == "allergy":
                if answer := await call("add_allergy", allergens=[luck.choice(["milk", "penuts", "eggs", "wheat"])]):
                    allergens = set(answer["allergens"])
            elif action == "diet" and luck.random() < .3:
                wish = luck.choice(list(DIETS))
                if await call("set_diet", diet=wish):
                    assert wish == diet or wish in STRICTER[diet]
                    diet = wish
            elif action == "nonsense":
                tool, argument = luck.choice([("add_to_cart", "dish_id"), ("add_to_cart", "quantity"), ("get_menu", "restaurant_id"), ("place_order", "confirmation_id"),
                                              ("place_order", "acknowledged_total"), ("search_restaurants", "query"), ("search_restaurants", "max_price"), ("track_order", "order_id"),
                                              ("cancel_order", "order_id"), ("get_usual", "restaurant"), ("add_allergy", "allergens"), ("preview_order", "max_total"),
                                              ("update_cart_item", "guest_id"), ("search_restaurants", "min_spice"), ("set_diet", "diet")])
                needed = {"add_to_cart": {"dish_id": luck.choice(nearby)}, "place_order": {"confirmation_id": "cnf_x"}, "update_cart_item": {"dish_id": "D0001", "quantity": 1}}
                value = luck.choice(NONSENSE)
                if value == "\ud83c":
                    continue  # half a character cannot be sent as JSON at all
                answer = await call(tool, **needed.get(tool, {}) | {argument: value})
                if tool == "add_allergy" and answer:
                    allergens = set(answer["allergens"])
                if tool == "add_to_cart" and answer:
                    cart = [item["dish_id"] for item in answer["items"]]
            elif action == "steal" and stolen:
                other = luck.choice(stolen)
                if other not in {preview["confirmation_id"] for preview in confirmations}:
                    assert await call("place_order", confirmation_id=other, acknowledged_total=500) is None
            elif action == "cancel":
                await call("cancel_order", order_id=luck.choice(orders)[0]["order_id"] if orders else "ord_x")
            elif action == "view":
                answer = await call("view_cart")
                assert answer["total"] == sum(item["price"] * item["quantity"] for item in answer["items"])
        headers = {"Authorization": f"Bearer {me.token}"}
        listed = (await web.get("/api/orders", headers=headers)).json()
        assert len(listed) == min(mine, 20)

    await asyncio.gather(*[shop(number) for number in range(12)])
    for order, preview, diet, allergens, city, budget in orders:
        dishes = [DISHES[item["dish_id"]] for item in order["items"]]
        assert order["total"] == preview["total"] == sum(DISHES[item["dish_id"]]["price"] * item["quantity"] for item in order["items"])
        assert len({d["restaurant_id"] for d in dishes}) == 1
        assert RESTAURANTS[dishes[0]["restaurant_id"]]["is_open"] and RESTAURANTS[dishes[0]["restaurant_id"]]["city"] == city
        assert all(DIETS[diet](d) and not allergens & set(d["allergens"]) for d in dishes), (order, diet, allergens)
        assert order["total"] <= min(2000, budget or 2000) or preview["ask_reasons"]
    print(f"\n{counts}, {len(orders)} orders")
    assert len(orders) > 3


async def test_nonsense_to_every_route_is_never_a_crash(web, shopper):
    """The web client of these tests raises an error if the app does, so a crash cannot pass as a status code."""
    luck = random.Random(5)
    headers = {"Authorization": f"Bearer {(await shopper()).token}"}
    routes = {("GET", "/api/restaurants/{}/menu"): [], ("GET", "/api/orders/{}"): [], ("POST", "/api/orders/{}/cancel"): [], ("GET", "/api/orders/{}/events"): [],
              ("GET", "/api/group/{}"): [], ("GET", "/api/group/{}/menu"): [], ("PUT", "/api/cart/items/{}"): ["quantity", "guest_id"],
              ("POST", "/api/cart/items"): ["dish_id", "quantity", "replace_cart"], ("POST", "/api/orders/preview"): ["max_total"],
              ("POST", "/api/orders"): ["confirmation_id", "acknowledged_total"], ("POST", "/api/signup"): ["email", "password", "name", "diet", "city", "allergens", "budget"],
              ("POST", "/api/login"): ["email", "password"], ("PUT", "/api/me"): ["name", "diet", "city", "address", "allergens", "budget", "lat", "lng"],
              ("POST", "/api/eval/token"): ["name", "diet", "city", "address", "allergens", "budget", "lat", "lng"], ("POST", "/api/group/{}/join"): ["name", "diet", "allergens"],
              ("GET", "/api/restaurants"): ["query", "cuisine", "max_price", "min_rating", "max_eta_minutes", "min_spice", "sort_by", "veg_only"],
              ("GET", "/api/plates"): ["diet", "allergens"], ("GET", "/g/{}"): []}
    good = {"dish_id": "D0001", "quantity": 1, "confirmation_id": "cnf_x", "email": "a@b.in", "password": "long enough 1", "name": "Asha", "diet": "veg", "city": "Pune"}
    for (method, path), fields in routes.items():
        for value in [v for v in NONSENSE if v != "\ud83c"]:
            url = path.replace("{}", luck.choice([str(value)[:200], "D0001"]).replace("/", "%2F").replace("?", "").replace("#", "").replace("\x00", "%00").replace("%s", "%25s") or "x")
            body = {key: good[key] for key in fields if key in good}
            if fields:
                body[luck.choice(fields)] = value
            if method == "GET":
                answer = await web.get(url, params={k: str(v)[:500] for k, v in body.items()}, headers=headers)
            else:
                answer = await web.request(method, url, content=json.dumps(body), headers=headers | {"Content-Type": "application/json"})
            assert answer.status_code < 500, (method, url, body, answer.text[:200])
