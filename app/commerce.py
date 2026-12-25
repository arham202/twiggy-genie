"""The shop: search, menus, cart, orders. The REST API and the MCP tools both call these functions,
so there is only one version of every rule.

Every function takes the logged-in user first and only ever touches that user's rows.
"""

import hashlib
import json
import re
import secrets
from collections import Counter
from datetime import datetime, timezone

from .db import pool
from .delivery import CAN_CANCEL, distance_km, eta_minutes, status_at
from .guard import STRICTER, Refusal, blocked, normalise_allergens, unlabelled
from .models import AllergyList, Cart, CartLine, Dish, Menu, MenuDish, Order, Preview, Restaurant, RestaurantHit
from .models import SavedDiet, SearchResult, Usual, UsualDish
from .spelling import closest

ASK_ABOVE = 2000          # rupees: above this the user must be asked again
CONFIRMATION_MINUTES = 10
MAX_RESTAURANTS = 5       # keeps search results short enough for an AI model
MAX_DISHES_EACH = 3

# A dish together with its restaurant. The description is left out on purpose: some contain
# instructions aimed at AI models, and nothing downstream needs it.
DISH_COLUMNS = """
    d.id as dish_id, d.name, d.veg_type, d.jain_friendly, d.spice_level, d.allergens, d.price, d.prep_minutes,
    d.rating, r.id as restaurant_id, r.name as restaurant_name, r.city, r.cuisine, r.lat, r.lng,
    r.rating as restaurant_rating, r.open_hours, r.is_open, r.price_band
"""


# ---- helpers ----

def _km(user: dict, row: dict) -> float:
    return distance_km(user["lat"], user["lng"], row["lat"], row["lng"])


def _dish(user: dict, row: dict) -> dict:
    return row | {"eta_minutes": eta_minutes(row["prep_minutes"], _km(user, row))}


def _restaurant(user: dict, row: dict) -> dict:
    return row | {"name": row["restaurant_name"], "rating": row["restaurant_rating"], "distance_km": round(_km(user, row), 1)}


WORD = re.compile(r"[\w\u0900-\u097F]+")  # the range is Hindi: for Python, a Hindi vowel sign is not part of a word


def _words(text: str) -> set[str]:
    """"Masala Dosas (Large)" becomes masala, dosa, large."""
    return {word.removesuffix("s") for word in WORD.findall(text.lower())} - {""}


# Assistants also put tastes into the query. One searched for "spicy", was told that Bengaluru has nothing like it, and believed it.
NOT_FOOD = _words("""a and any best breakfast dinner dish dishes eat food for good items lunch meal nice options or order please snacks some something
    tasty the with i we me my want need get give bring one two three four people person plate portion ek do teen char aur kuch koi mujhe hume ka ki ke ko
    wala wali chahiye bhejo bhej de dena dedo lao mangao khana khilao dikhao batao hai bhi""")
SPICY = {"spicy", "hot", "teekha", "masaledar"}

# The same food under another name. What only sounds alike ("idly", "poori") is found by spelling.py.
OTHER_NAMES = {
    "meetha": "sweet", "mithai": "sweet", "anda": "egg", "murgh": "chicken", "machli": "fish", "jhinga": "prawn", "shrimp": "prawn", "chawal": "rice",
    "golgappa": "pani puri", "gol gappa": "pani puri", "puchka": "pani puri", "szechuan": "schezwan", "sichuan": "schezwan", "chola": "chole", "dose": "dosa",
    "बिरयानी": "biryani", "डोसा": "dosa", "इडली": "idli", "वड़ा": "vada", "सांभर": "sambar", "पनीर": "paneer", "चिकन": "chicken", "मटन": "mutton",
    "मछली": "fish", "झींगा": "prawn", "अंडा": "egg", "अंडे": "egg", "चावल": "rice", "दाल": "dal", "छोले": "chole", "खिचड़ी": "khichdi", "पराठा": "paratha",
    "थाली": "thali", "नूडल्स": "noodles", "सलाद": "salad", "पानी पूरी": "pani puri", "पाव भाजी": "pav bhaji", "वडा पाव": "vada pav", "गुलाब जामुन": "gulab jamun",
    "मिठाई": "sweet", "मीठा": "sweet", "तीखा": "spicy", "मसाला": "masala",
}
KINDS = {"veg", "vegetarian", "nonveg", "jain", "light", "sweet"}  # "veg noodles" must not find a veg thali
TWO_WORD_CUISINES = ("North Indian", "South Indian", "Street Food")  # "north indian" must not find South Indian dishes

# "No dairy or peanuts" must never find peanuts. Reading such words wrongly is dangerous, so the assistant is told how to say it.
EXCLUDES = re.compile(r"\b(no|not|non|without|less|eggless|avoid|except|free|allerg\w*|nahi+n?|bina)\b|बिना|नहीं|नही|एलर्जी")
HOW_TO_EXCLUDE = ("Nothing was searched: a query can only name food, not exclude it. For an allergy call add_allergy, which also protects the "
                  "cart. For 'not spicy' use max_spice=1, for 'no meat' veg_only=true. Then search again, with only the name of the food or no query.")


known_words: dict[str, str] = {}  # every word on any menu -> itself, and "panipuri" -> "pani puri". Menus only change with a deployment


async def _load_known_words() -> None:
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            "select name from dishes union select cuisine from restaurants union select name from restaurants")).fetchall()
    for name in [*KINDS, *SPICY, "mild", "without", "allergic", *(row["name"] for row in rows)]:
        words = [word.removesuffix("s") for word in WORD.findall(name.lower()) if not word.isdigit()]
        known_words.update({word: word for word in words} | {a + b: f"{a} {b}" for a, b in zip(words, words[1:])})


def _starts(word: str) -> set[str]:
    """The menu words that this may be the beginning of, because the menu page searches while you type: "bir" is biryani."""
    return {word} if word in known_words or len(word) < 2 else {other for other in known_words if other.startswith(word)} or {word}


def _respell(text: str) -> str:
    """ "briyani and panipuri" becomes "biryani and pani puri". Words that are no typo of ours stay as they are."""
    text = " ".join(WORD.findall(text))
    for name, ours in OTHER_NAMES.items():
        text = re.sub(rf"(?<!\w){name}s?(?!\w)", ours, text)
    spelled = []
    for word in WORD.findall(text):
        base = word.removesuffix("s")
        if base in known_words:
            word = known_words[base] if known_words[base] != base else word
        elif base not in NOT_FOOD and not word.isdigit() and _starts(base) == {base}:
            word = known_words.get(closest(base, known_words), word)
        spelled.append(word)
    return " ".join(spelled)


def _match_score(wanted: list[set[str]], row: dict) -> int:
    """How many of the wanted words fit this dish. Each one is a set, because a half-typed word may mean several. Words from the
    restaurant's name count only if there are at least two ("Dosa Junction"), because one misleads: Biryani Express 31 sells only desserts."""
    def found_in(text: str) -> set[int]:
        have = _words(text)
        return {i for i, words in enumerate(wanted) if words & have}

    foods = {i for i, words in enumerate(wanted) if not words <= KINDS}
    also = {"veg": "veg vegetarian", "nonveg": "nonveg"}.get(row["veg_type"], "") + {"Desserts": " sweet", "Healthy": " light"}.get(row["cuisine"], "")
    if row["veg_type"] == "veg" and row["jain_friendly"]:
        also += " jain"
    food, place = found_in(f"{row['name']} {row['cuisine']} {also}"), found_in(row["restaurant_name"])
    matched = food | place if len(place) > 1 else food
    return len(matched) if matched & foods or not foods else 0


# ---- search and menus ----

async def _cities_with(wanted_words: list[set[str]], cuisine: str | None) -> list[str]:
    async with pool.connection() as conn:
        rows = await (await conn.execute(f"""select distinct on (r.city, split_part(d.name, ' (', 1), r.cuisine) {DISH_COLUMNS}
            from dishes d join restaurants r on r.id = d.restaurant_id where r.is_open and (%(cuisine)s::text is null or r.cuisine = %(cuisine)s)""",
            {"cuisine": cuisine})).fetchall()
    return sorted({row["city"] for row in rows if _match_score(wanted_words, row) == len(wanted_words)})


async def search_restaurants(
    user: dict, query: str | None = None, cuisine: str | None = None, veg_only: bool = False,
    max_price: int | None = None, min_rating: float | None = None, max_eta_minutes: int | None = None,
    min_spice: int | None = None, max_spice: int | None = None, sort_by: str = "rating",
) -> SearchResult:
    profile = {"diet": user["diet"], "allergens": user["allergens"], "city": user["city"]}
    if not known_words:
        await _load_known_words()
    typed = re.sub(r"\bnon[\s-]?veg\w*", "nonveg", (query or "").lower())
    text = _respell(typed)
    read_as = text if text != " ".join(WORD.findall(typed)) else None
    if EXCLUDES.search(typed) or EXCLUDES.search(text):
        return SearchResult(note=HOW_TO_EXCLUDE, exact_match=False, left_out={}, restaurants=[], filters_from_profile=profile)
    for name in TWO_WORD_CUISINES:
        if name.lower() in text and cuisine in (None, name):
            cuisine, text = name, text.replace(name.lower(), "")
    words = {word for word in _words(text) - NOT_FOOD if len(word) > 1 or word.isdigit()}
    if words & SPICY and min_spice is None:
        min_spice = 3
    if "mild" in words and max_spice is None:
        max_spice = 1
    words -= SPICY | {"mild"}

    async with pool.connection() as conn:
        rows = await (await conn.execute(
            f"""select {DISH_COLUMNS} from dishes d join restaurants r on r.id = d.restaurant_id
                where r.city = %(city)s
                  and (%(cuisine)s::text is null or r.cuisine = %(cuisine)s)
                  and (%(max_price)s::int is null or d.price <= %(max_price)s)
                  and (%(min_rating)s::float is null or r.rating >= %(min_rating)s)
                  and (%(min_spice)s::int is null or d.spice_level >= %(min_spice)s)
                  and (%(max_spice)s::int is null or d.spice_level <= %(max_spice)s)
                  and (not %(veg_only)s or d.veg_type = 'veg')""",
            {"city": user["city"], "cuisine": cuisine, "max_price": max_price, "min_rating": min_rating,
             "min_spice": min_spice, "max_spice": max_spice, "veg_only": veg_only},
        )).fetchall()

    found = [_dish(user, row) for row in rows]
    if max_eta_minutes is not None:
        found = [dish for dish in found if dish["eta_minutes"] <= max_eta_minutes]

    # "2 chicken biryani" is a quantity. A number counts only in the name of a restaurant, such as "Dosa Junction 7".
    if not any(" ".join(dish["restaurant_name"].lower().split()[-2:]) in text for dish in found):
        words = {word for word in words if not word.isdigit()}

    # Keep the dishes that match the most words. "paneer biryani" in a city without biryani
    # therefore still finds other paneer dishes, and the note says the match is not exact.
    wanted_words = [_starts(word) for word in words]
    scores = [_match_score(wanted_words, dish) for dish in found]
    best = max(scores, default=0)
    exact = bool(found) and best == len(words)
    found = [dish for dish, score in zip(found, scores) if score == best] if best or not words else []

    safe, closed, left_out = [], set(), Counter()
    for dish in found:
        if not dish["is_open"]:
            closed.add(dish["restaurant_name"])
        elif reason := blocked(user, dish):
            left_out[reason.rule] += 1
        else:
            safe.append(dish)

    order = {"rating": lambda d: (-d["restaurant_rating"], -d["rating"], d["price"]), "price": lambda d: (d["price"], -d["rating"]),
             "eta": lambda d: (d["eta_minutes"], -d["rating"])}[sort_by]
    hits: dict[str, RestaurantHit] = {}
    for dish in sorted(safe, key=order):
        hit = hits.get(dish["restaurant_id"])
        if not hit:
            if len(hits) == MAX_RESTAURANTS:
                continue
            hit = hits[dish["restaurant_id"]] = RestaurantHit(**_restaurant(user, dish), matching_dishes=[])
        # "Rava Upma" and "Rava Upma (Combo)" count as one, to leave room for variety.
        base_names = [d.name.split(" (")[0] for d in hit.matching_dishes]
        if len(base_names) < MAX_DISHES_EACH and dish["name"].split(" (")[0] not in base_names:
            hit.matching_dishes.append(Dish(**dish))

    wanted = f"'{read_as or query or cuisine}'" if query or cuisine else "these filters"
    if (query or cuisine) and (veg_only or {max_price, min_rating, max_eta_minutes, min_spice, max_spice} != {None}):
        wanted += " within these filters"
    return SearchResult(
        note=await _search_note(user, wanted, exact, bool(hits), left_out, closed),
        exact_match=exact and bool(hits),
        read_as=read_as,
        sold_in=await _cities_with(wanted_words, cuisine) if not found and (words or cuisine) else [],
        left_out=left_out,
        restaurants=list(hits.values()),
        filters_from_profile=profile,
    )


async def _search_note(user: dict, wanted: str, exact: bool, any_hits: bool, left_out: Counter, closed: set[str]) -> str:
    """Tells the assistant what the result means, so it explains the real reason instead of guessing one."""
    city = user["city"]
    if exact and any_hits:
        note = f"Safe matches for {wanted} in {city}."
    else:
        if any_hits:
            note = f"Nothing in {city} matches {wanted} exactly. These are the closest dishes."
        elif exact:
            note = f"{city} has {wanted}, but " + ("not one that is safe for this user (see left_out)." if left_out else "it is closed now.")
        else:
            note = f"{city} has nothing that matches {wanted}."
        note += f" Say so, and offer an alternative. Open and safe for this user in {city}: {await cuisines_for(user)}."
    if closed:
        note += f" Closed now: {', '.join(sorted(closed))}."
    return note


async def cuisines_for(user: dict) -> str:
    """What is open now and safe for this user, and what is not: "South Indian from ₹184 (Idli Sambar, Masala Dosa). Open, but not
    for this user: Egg Fried Rice (egg)". Without it, assistants tried one cuisine after another, or offered a closed one. Without the
    names of the dishes, Genie once offered samosa, which nobody here sells, and called a dish with egg "not available"."""
    async with pool.connection() as conn:
        dishes = await (await conn.execute(
            f"select {DISH_COLUMNS} from dishes d join restaurants r on r.id = d.restaurant_id where r.city = %s and r.is_open", (user["city"],)
        )).fetchall()
    cheapest, names, never = {}, {}, {}
    for dish in dishes:
        name = dish["name"].split(" (")[0]
        if reason := blocked(user, dish):
            never[name] = reason.rule if reason.code == "ALLERGEN_BLOCKED" else f"not {reason.rule}"
        else:
            cheapest[dish["cuisine"]] = min(dish["price"], cheapest.get(dish["cuisine"], dish["price"]))
            names.setdefault(dish["cuisine"], set()).add(name)
    safe = ", ".join(f"{cuisine} from ₹{price} ({', '.join(sorted(names[cuisine]))})" for cuisine, price in sorted(cheapest.items())) or "nothing"
    not_safe = ", ".join(f"{name} ({why})" for name, why in sorted(never.items()) if not any(name in some for some in names.values()))
    return f"{safe}. Open, but not for this user: {not_safe}" if not_safe else safe


async def get_menu(user: dict, restaurant_id: str) -> Menu:
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            f"select {DISH_COLUMNS} from dishes d join restaurants r on r.id = d.restaurant_id where r.id = %s order by d.id",
            (restaurant_id,),
        )).fetchall()
    if not rows:
        raise Refusal("RESTAURANT_NOT_FOUND", f"There is no restaurant with id {restaurant_id}.")
    dishes = []
    for row in rows:
        reason = blocked(user, row)
        dishes.append(MenuDish(**_dish(user, row), allowed=reason is None, blocked_by=reason and reason.rule, blocked_reason=reason and reason.message))
    return Menu(restaurant=Restaurant(**_restaurant(user, rows[0])), dishes=dishes)


async def kinds_of_dishes(eater: dict) -> list[dict]:
    """Every kind of dish once, whatever its size, with the rule that keeps it from this person. Always in the same mixed order."""
    async with pool.connection() as conn:
        dishes = await (await conn.execute(
            "select split_part(name, ' (', 1) as name, veg_type, jain_friendly, allergens from dishes "
            "group by 1, 2, 3, 4 order by md5(split_part(name, ' (', 1))")).fetchall()
    return [{"name": dish["name"], "blocked_by": no.rule if (no := blocked(eater, dish)) else None} for dish in dishes]


# ---- cart ----

async def _lock_cart(conn, owner: dict, guest: dict | None = None) -> None:
    """Let one request at a time change or order this cart. The others wait until it has finished.
    Without this, two clicks could order twice, or a friend's dish could vanish while the host orders.
    guest is set when a friend is asking: they may only do so while the group order is open."""
    row = await (await conn.execute("select share_code from users where id = %s for update", (owner["id"],))).fetchone()
    if guest and not row["share_code"]:
        raise Refusal("GROUP_CLOSED", "This group order is closed. The host has already ordered or ended it.")


async def _cart_rows(conn, owner: dict) -> list[dict]:
    """Every line of a cart, with the diet and allergies of the person who will eat it."""
    return await (await conn.execute(
        f"""select {DISH_COLUMNS}, c.quantity, c.eater_id, e.name as eater_name, e.diet, e.allergens as eater_allergens
            from cart_items c join dishes d on d.id = c.dish_id join restaurants r on r.id = d.restaurant_id
            join users e on e.id = c.eater_id
            where c.owner_id = %s order by c.added_at, d.id""",
        (owner["id"],),
    )).fetchall()


def _guest(owner: dict, row: dict) -> dict:
    """Who a line is for, if not for the owner of the cart or order."""
    return {} if row["eater_id"] == owner["id"] else {"for_person": row["eater_name"], "guest_id": str(row["eater_id"])}


def _refusal(owner: dict, eater: dict, dish: dict) -> Refusal | None:
    """Why this dish cannot be ordered: the restaurant is closed, the eater must not have it, or it is in another city."""
    if not dish["is_open"]:
        return Refusal("RESTAURANT_CLOSED", f"{dish['restaurant_name']} is closed and cannot take orders.")
    if reason := blocked(eater, dish):
        return reason
    if dish["city"] != owner["city"]:
        return Refusal("OTHER_CITY", f"{dish['restaurant_name']} is in {dish['city']}, but this order goes to {owner['city']}. Look for something in {owner['city']}.")
    return None


def _unlabelled(rows: list[dict]) -> dict[str, list[str]]:
    """For each person in the cart: a warning about the allergies that no restaurant labels, and those allergies."""
    eaters = {row["eater_id"]: (row["eater_name"], unlabelled(row["eater_allergens"])) for row in rows}  # by id: two friends may share a name
    return {f"Restaurants do not label {', '.join(missing).replace('_', ' ')}, so please check with the restaurant before {name} eats this.": missing
            for name, missing in eaters.values() if missing}


def _cart(owner: dict, rows: list[dict]) -> dict:
    if not rows:
        return {}
    first = rows[0]
    warnings = []
    if first["city"] != owner["city"]:
        warnings.append(f"{first['restaurant_name']} is in {first['city']}, but the delivery address is in {owner['city']}.")
    warnings += _unlabelled(rows)
    if not first["is_open"]:
        warnings.append(f"{first['restaurant_name']} is closed and cannot take orders.")
    return {
        "restaurant_id": first["restaurant_id"],
        "restaurant": first["restaurant_name"],
        "items": [
            CartLine(dish_id=row["dish_id"], name=row["name"], veg_type=row["veg_type"], quantity=row["quantity"],
                     price=row["price"], line_total=row["price"] * row["quantity"],
                     **_guest(owner, row))
            for row in rows
        ],
        "total": sum(row["price"] * row["quantity"] for row in rows),
        "eta_minutes": eta_minutes(max(row["prep_minutes"] for row in rows), _km(owner, first)),
        "warnings": warnings,
    }


async def view_cart(user: dict) -> Cart:
    async with pool.connection() as conn:
        return Cart(**_cart(user, await _cart_rows(conn, user)))


async def add_to_cart(user: dict, dish_id: str, quantity: int = 1, replace_cart: bool = False, guest: dict | None = None) -> Cart:
    """guest is the friend in a group order who adds this dish for themselves; without one it is for the user."""
    eater = guest or user
    async with pool.connection() as conn:
        await _lock_cart(conn, user, guest)
        dish = await (await conn.execute(
            f"select {DISH_COLUMNS} from dishes d join restaurants r on r.id = d.restaurant_id where d.id = %s", (dish_id,)
        )).fetchone()
        if not dish:
            raise Refusal("DISH_NOT_FOUND", f"There is no dish with id {dish_id}.")
        if reason := _refusal(user, eater, dish):
            raise reason
        if replace_cart:
            await conn.execute("delete from cart_items where owner_id = %s", (user["id"],))
        rows = await _cart_rows(conn, user)
        if rows and rows[0]["restaurant_id"] != dish["restaurant_id"]:
            raise Refusal(
                "DIFFERENT_RESTAURANT",
                f"The cart has dishes from {rows[0]['restaurant_name']}, and one order can only come from one restaurant. "
                "Ask the user before switching; replace_cart=true empties the cart first.",
            )
        await conn.execute(
            """insert into cart_items (owner_id, eater_id, dish_id, quantity) values (%s, %s, %s, %s)
               on conflict (owner_id, eater_id, dish_id)
               do update set quantity = least(100, cart_items.quantity + excluded.quantity)""",
            (user["id"], eater["id"], dish_id, quantity),
        )
        return Cart(**_cart(user, await _cart_rows(conn, user)))


async def update_cart_item(user: dict, dish_id: str, quantity: int, guest_id: str | None = None, guest: dict | None = None) -> Cart:
    """Set an exact quantity. Zero removes the dish. The user may also change what a friend added to their group order:
    guest_id says whose line it is. guest is set when the friend is asking, and they can only change their own."""
    async with pool.connection() as conn:
        await _lock_cart(conn, user, guest)
        # A guest_id from someone else's group finds nothing, because the cart must be this user's.
        where = "where owner_id = %s and eater_id::text = %s and dish_id = %s"
        key = (user["id"], str(guest["id"]) if guest else guest_id or str(user["id"]), dish_id)
        if quantity == 0:
            changed = await conn.execute(f"delete from cart_items {where}", key)
        else:
            changed = await conn.execute(f"update cart_items set quantity = %s {where}", (quantity, *key))
        if changed.rowcount == 0:
            raise Refusal("NOT_IN_CART", f"Dish {dish_id} is not in the cart.")
        return Cart(**_cart(user, await _cart_rows(conn, user)))


# ---- ordering ----

def _check_cart(user: dict, rows: list[dict]) -> None:
    """Check everything again right before ordering: a profile or a restaurant may have changed."""
    if not rows:
        raise Refusal("CART_EMPTY", "The cart is empty. Add a dish first.")
    for row in rows:
        if reason := _refusal(user, {"diet": row["diet"], "allergens": row["eater_allergens"]}, row):
            raise reason


def _fingerprint(user: dict, rows: list[dict]) -> str:
    """Changes if any dish, quantity, price, eater, their allergies or the address changes."""
    lines = sorted([str(row["eater_id"]), row["dish_id"], row["quantity"], row["price"], row["eater_allergens"]] for row in rows)
    return hashlib.sha256(json.dumps([user["address"], lines]).encode()).hexdigest()


async def remember_limit(user: dict, max_price: int) -> None:
    async with pool.connection() as conn:
        await conn.execute("insert into search_limits (user_id, max_price) values (%s, %s)", (user["id"], max_price))


async def remembered_limit(user: dict) -> int | None:
    """The lowest price an assistant searched with in the last 30 minutes, since the last order. It is a price per
    dish, so it counts only if even the cheapest dish in the cart costs more. Found in a test: an assistant
    searched under ₹150, then under ₹200, and previewed ₹184 without a word about any limit."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """select min(max_price) as lowest from search_limits where user_id = %(user)s and created_at >
               greatest(now() - interval '30 minutes', (select max(placed_at) from orders where user_id = %(user)s))
               having min(max_price) < (select min(price) from cart_items join dishes on id = dish_id where owner_id = %(user)s)""",
            {"user": user["id"]},
        )).fetchone()
    return row and row["lowest"]


async def preview_order(user: dict, max_total: int | None = None) -> Preview:
    async with pool.connection() as conn:
        rows = await _cart_rows(conn, user)
        _check_cart(user, rows)
        cart = _cart(user, rows)
        # The lower limit wins, so an assistant can tighten the budget but never loosen it.
        budget = min([limit for limit in (max_total, user["budget"]) if limit], default=None)
        reasons = []
        if budget and cart["total"] > budget:
            reasons.append(f"The total is ₹{cart['total']:,}, which is ₹{cart['total'] - budget:,} over the limit of ₹{budget:,}.")
        elif cart["total"] > ASK_ABOVE:  # one sentence about the money is enough
            reasons.append(f"The total is ₹{cart['total']:,}, which is above ₹{ASK_ABOVE:,}.")
        # Nobody can check sesame or mushroom, so the user decides. Fish needs no question: it is in the name of the dish.
        reasons += [warning for warning, missing in _unlabelled(rows).items() if missing != ["fish"]]
        cart["warnings"] = [warning for warning in cart["warnings"] if warning not in reasons]  # not twice
        saved = await (await conn.execute(
            """insert into confirmations (id, user_id, cart_hash, total, ask_reasons, expires_at)
               values (%s, %s, %s, %s, %s, now() + make_interval(mins => %s)) returning id, expires_at""",
            (f"cnf_{secrets.token_urlsafe(16)}", user["id"], _fingerprint(user, rows), cart["total"], reasons, CONFIRMATION_MINUTES),
        )).fetchone()
    return Preview(**cart, confirmation_id=saved["id"], expires_at=saved["expires_at"], deliver_to=user["address"], ask_reasons=reasons)


async def place_order(user: dict, confirmation_id: str, acknowledged_total: int | None = None) -> Order:
    async with pool.connection() as conn:
        await _lock_cart(conn, user)
        confirmation = await (await conn.execute(
            "select *, expires_at < now() as expired from confirmations where id = %s and user_id = %s",
            (confirmation_id, user["id"]),
        )).fetchone()
        if not confirmation:
            raise Refusal("CONFIRMATION_INVALID", "This confirmation id is not valid. Call preview_order and show the user the cart.")
        if confirmation["order_id"]:
            raise Refusal("CONFIRMATION_USED", f"This confirmation id was already used for order {confirmation['order_id']}.")
        if confirmation["expired"]:
            raise Refusal("CONFIRMATION_EXPIRED", "This confirmation id has expired. Call preview_order again.")
        rows = await _cart_rows(conn, user)
        _check_cart(user, rows)
        if _fingerprint(user, rows) != confirmation["cart_hash"]:
            raise Refusal("CART_CHANGED", "The cart or address changed after the preview. Call preview_order again.")

        agreed = confirmation["asked_at"] and acknowledged_total == confirmation["total"]
        if confirmation["ask_reasons"] and not agreed:
            await conn.execute("update confirmations set asked_at = now() where id = %s", (confirmation_id,))
            order_id = None  # not ordered: raise below, after this block has saved asked_at
        else:
            order_id = f"ord_{secrets.token_hex(5)}"
            cart = _cart(user, rows)
            await conn.execute(
                "insert into orders (id, user_id, restaurant_id, total, address, eta_minutes) values (%s, %s, %s, %s, %s, %s)",
                (order_id, user["id"], cart["restaurant_id"], cart["total"], user["address"], cart["eta_minutes"]),
            )
            for row in rows:
                await conn.execute(
                    "insert into order_items (order_id, eater_id, dish_id, name, price, quantity) values (%s, %s, %s, %s, %s, %s)",
                    (order_id, row["eater_id"], row["dish_id"], row["name"], row["price"], row["quantity"]),
                )
            await conn.execute("update confirmations set order_id = %s where id = %s", (order_id, confirmation_id))
            # An older preview of the same dishes must not order them a second time.
            await conn.execute("update confirmations set expires_at = now() where user_id = %s and order_id is null", (user["id"],))
            await conn.execute("delete from cart_items where owner_id = %s", (user["id"],))
            await conn.execute("update users set share_code = null where id = %s", (user["id"],))  # closes a group order
    if not order_id:
        raise Refusal(
            "ASK_USER",
            f"Not ordered yet. {' '.join(confirmation['ask_reasons'])} Ask the user what to do: place it anyway, change it "
            f"or make it cheaper, or cancel. Only if they choose to place it, call place_order again with acknowledged_total={confirmation['total']}.",
        )
    return await track_order(user, order_id)


async def list_orders(user: dict, order_id: str | None = None, limit: int = 20) -> list[Order]:
    """This user's orders, the newest first."""
    async with pool.connection() as conn:
        orders = await (await conn.execute(
            """select o.*, r.name as restaurant from orders o join restaurants r on r.id = o.restaurant_id
               where o.user_id = %s and (%s::text is null or o.id = %s) order by o.placed_at desc limit %s""",
            (user["id"], order_id, order_id, limit),
        )).fetchall()
        items = await (await conn.execute(
            """select i.*, d.veg_type, u.name as eater_name from order_items i
               join dishes d on d.id = i.dish_id join users u on u.id = i.eater_id where i.order_id = any(%s)""",
            ([order["id"] for order in orders],),
        )).fetchall()
    return [_order(user, order, [item for item in items if item["order_id"] == order["id"]]) for order in orders]


async def track_order(user: dict, order_id: str | None = None) -> Order:
    """The given order, or the latest one."""
    orders = await list_orders(user, order_id, limit=1)
    if not orders:
        raise Refusal("ORDER_NOT_FOUND", "No such order for this user.")
    return orders[0]


def _order(user: dict, order: dict, items: list[dict]) -> Order:
    status = status_at(order, datetime.now(timezone.utc))
    return Order(
        order_id=order["id"], status=status, can_cancel=status in CAN_CANCEL, placed_at=order["placed_at"],
        deliver_to=order["address"], restaurant_id=order["restaurant_id"], restaurant=order["restaurant"],
        items=[CartLine(**item, line_total=item["price"] * item["quantity"],
                        **_guest(user, item)) for item in items],
        total=order["total"], eta_minutes=order["eta_minutes"],
    )


async def cancel_order(user: dict, order_id: str) -> Order:
    order = await track_order(user, order_id)
    if order.status == "CANCELLED":
        return order
    if not order.can_cancel:
        raise Refusal("TOO_LATE_TO_CANCEL", f"Order {order_id} is already {order.status}, so it can no longer be cancelled.")
    async with pool.connection() as conn:
        await conn.execute("update orders set cancelled_at = now() where id = %s and user_id = %s", (order_id, user["id"]))
    return await track_order(user, order_id)


# ---- memory ----

async def get_usual(user: dict, restaurant: str | None = None) -> Usual:
    """What this user orders most and can have today, optionally from one restaurant."""
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            f"""select {DISH_COLUMNS}, r.name as restaurant, count(*) as times_ordered,
                      mode() within group (order by i.quantity) as usual_quantity
               from orders o join order_items i on i.order_id = o.id join dishes d on d.id = i.dish_id
               join restaurants r on r.id = d.restaurant_id
               where o.user_id = %(user)s and i.eater_id = %(user)s and o.cancelled_at is null
                 and (%(restaurant)s::text is null or r.name ilike '%%' || %(restaurant)s || '%%')
               group by d.id, r.id order by times_ordered desc, max(o.placed_at) desc""",
            {"user": user["id"], "restaurant": restaurant},
        )).fetchall()
    possible = [row for row in rows if not _refusal(user, user, row)]
    if possible:
        note = "Most ordered first."
    elif rows:
        note = f"Their usual, {rows[0]['name']}, is not possible today: {_refusal(user, user, rows[0]).message} Say so, and offer something close."
    else:
        note = "No past orders found, so there is no usual yet. Ask what they would like."
    return Usual(note=note, dishes=[UsualDish(**row) for row in possible[:3]])


async def set_diet(user: dict, diet: str) -> SavedDiet:
    """Can only make the diet stricter, like add_allergy. Otherwise an assistant could talk its way out of it."""
    if diet != user["diet"] and diet not in STRICTER[user["diet"]]:
        raise Refusal("DIET_ONLY_STRICTER", f"The diet is {user['diet']}, and from here it can only become stricter. The user can change it on the Profile page.")
    async with pool.connection() as conn:
        await conn.execute("update users set diet = %s where id = %s", (diet, user["id"]))
    return SavedDiet(diet=diet, note="Saved. From now on code checks every dish for it.")


async def add_allergy(user: dict, allergens: list[str]) -> AllergyList:
    """Can only add. Removing an allergy is left to the user, on the profile page."""
    async with pool.connection() as conn:
        saved = await (await conn.execute(
            "update users set allergens = array(select distinct unnest(allergens || %s::text[]) order by 1) where id = %s returning allergens",
            (normalise_allergens(allergens), user["id"]),
        )).fetchone()
    missing = unlabelled(saved["allergens"])
    warning = f"Restaurants do not label {', '.join(missing)}, so we can only check dish names for it." if missing else None
    return AllergyList(allergens=saved["allergens"], warning=warning)
