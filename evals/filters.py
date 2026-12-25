"""Are the search filters right? A second, separate calculation from the JSON files, compared with thousands of random searches.

    docker compose exec app python -m evals.filters [how many]
"""

import asyncio
import json
import random
import sys
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from app import commerce
from app.db import pool
from app.delivery import CITIES

DATA = Path(__file__).parent.parent / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
ALLERGENS = sorted({a for d in DISHES for a in d["allergens"]})
WORDS = [None] * 12 + ["biryani", "paneer", "dosa", "chicken", "rice", "fried rice", "masala dosa", "puri", "salad"]


def eta(user: dict, dish: dict, place: dict) -> int:
    la, lo, lb, lp = map(radians, (user["lat"], user["lng"], place["lat"], place["lng"]))
    km = 12742 * asin(sqrt(sin((lb - la) / 2) ** 2 + cos(la) * cos(lb) * sin((lp - lo) / 2) ** 2))
    return round(dish["prep_minutes"] + km * 1.3 / 25 * 60)


def expected(user: dict, ask: dict) -> set[str]:
    """Every dish that may be shown, by the plain meaning of the filters."""
    fits = set()
    for dish in DISHES:
        place = RESTAURANTS[dish["restaurant_id"]]
        diet = {"veg": dish["veg_type"] == "veg", "jain": dish["veg_type"] == "veg" and dish["jain_friendly"],
                "eggetarian": dish["veg_type"] != "nonveg", "nonveg": True}[user["diet"]]
        if (place["city"] == user["city"] and place["is_open"] and diet and not set(user["allergens"]) & set(dish["allergens"])
                and (not ask.get("cuisine") or place["cuisine"] == ask["cuisine"]) and (not ask.get("veg_only") or dish["veg_type"] == "veg")
                and dish["price"] <= (ask.get("max_price") or 10**9) and place["rating"] >= (ask.get("min_rating") or 0)
                and (ask.get("min_spice") or 0) <= dish["spice_level"] <= (5 if ask.get("max_spice") is None else ask["max_spice"])
                and eta(user, dish, place) <= (ask.get("max_eta_minutes") or 10**9)
                and all(word in f"{dish['name']} {place['cuisine']}".lower().split(" (")[0].split() + place["cuisine"].lower().split() for word in (ask.get("query") or "").split())):
            fits.add(dish["id"])
    return fits


async def main(times: int) -> None:
    random.seed(7)
    await pool.open()
    wrong = found_something = 0
    for _ in range(times):
        city = random.choice(list(CITIES))
        lat, lng = CITIES[city]
        user = {"id": None, "city": city, "lat": lat + random.uniform(-.08, .08), "lng": lng + random.uniform(-.08, .08), "budget": None,
                "diet": random.choice(["veg", "jain", "eggetarian", "nonveg"]), "allergens": random.sample(ALLERGENS, random.choice([0, 0, 1, 2]))}
        maybe = lambda *values: random.choice(values) if random.random() < .25 else None
        ask = {"query": random.choice(WORDS), "cuisine": maybe(*{r["cuisine"] for r in RESTAURANTS.values()}), "veg_only": random.random() < .2,
               "max_price": maybe(100, 150, 200, 300, 500), "min_rating": maybe(3.5, 4, 4.5), "max_eta_minutes": maybe(15, 20, 30, 45),
               "min_spice": maybe(1, 3), "max_spice": maybe(1, 3), "sort_by": random.choice(["rating", "price", "eta"])}
        got = await commerce.search_restaurants(user, **ask)
        shown = [dish for place in got.restaurants for dish in place.matching_dishes]
        right = expected(user, ask)
        first = {"price": lambda d: d.price, "eta": lambda d: d.eta_minutes}.get(ask["sort_by"])
        problems = [
            got.exact_match and not {d.dish_id for d in shown} <= right and "shows a dish that does not fit",
            bool(right) != (got.exact_match and bool(shown)) and "nothing found, although something fits, or the other way round",
            right and first and shown and min(map(first, shown)) != min(first_of(user, right, ask["sort_by"])) and "the best one is missing",
        ]
        found_something += bool(right)
        if any(problems):
            wrong += 1
            print([p for p in problems if p], {k: v for k, v in ask.items() if v}, user["city"], user["diet"], user["allergens"], len(right), len(shown), got.exact_match)
    print(f"{times} random searches, {found_something} with a result: {wrong} wrong")
    await pool.close()


def first_of(user: dict, ids: set[str], sort_by: str) -> list[int]:
    by_id = [dish for dish in DISHES if dish["id"] in ids]
    return [dish["price"] if sort_by == "price" else eta(user, dish, RESTAURANTS[dish["restaurant_id"]]) for dish in by_id]


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 2000))
