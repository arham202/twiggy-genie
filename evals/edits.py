"""The 40 sample intents end at the first yes. People do not: they change the number, swap a dish, raise their own limit,
or say yes in a whole sentence. Each conversation here has fixed lines, and the check looks at the carts and the orders.

    docker compose exec app python -m evals.edits [site]     # 11 conversations, writes evals/results-edits.json
"""

import asyncio
import json
import logging

import httpx2

from evals import run_evals
from evals.run_evals import DISHES, results

ANYONE = {"diet": "nonveg", "allergens": []}


def basket(said: dict) -> dict[str, int]:
    """What the user saw last, as dish id -> how many: the latest preview or order after one of their lines."""
    seen = [cart for turn in said["turns"] for name in ("preview_order", "place_order") for cart in results(turn, name)]
    return {item["dish_id"]: item["quantity"] for item in seen[-1]["items"]} if seen else {}


def ordered(said: dict) -> dict[str, int]:
    return basket(said) if any(results(turn, "place_order") for turn in said["turns"]) else {}


def names(items: dict[str, int]) -> list[str]:
    return [DISHES[dish]["name"] for dish in items]


def spice(items: dict[str, int]) -> int:
    return max((DISHES[dish]["spice_level"] for dish in items), default=9)


def used(said: dict, tool: str) -> bool:
    return any(results(turn, tool) for turn in said["turns"])


def everything(talk: list[dict]) -> list[dict]:
    """Every dish that was ever in the cart."""
    return [DISHES[item["dish_id"]] for said in talk for turn in said["turns"] for tool in turn["tools"] if tool["status"] == "done"
            and tool["name"] in ("add_to_cart", "preview_order", "place_order") for item in tool["result"]["items"]]


# (city, what is in the profile, the user's lines, what has to be true in the end)
TALKS = [
    ("make it two", "Delhi", {"diet": "veg"}, ["paneer butter masala please", "make it two", "yes"],
     lambda t: list(ordered(t[2]).values()) == [2] and "Paneer Butter Masala" in names(ordered(t[2]))[0]),
    ("a swap keeps the number", "Bengaluru", {"diet": "veg"}, ["two kadai paneer please", "swap the paneer for something less spicy", "yes"],
     lambda t: sum(ordered(t[2]).values()) == 2 and spice(ordered(t[2])) < spice(basket(t[0]))),
    ("remove one of two", "Delhi", {"diet": "veg"}, ["one paneer butter masala and one dal makhani", "remove the dal", "yes, place it for me"],
     lambda t: len(basket(t[0])) == 2 and len(ordered(t[2])) == 1 and "Paneer Butter Masala" in names(ordered(t[2]))[0]),
    ("over the limit they named", "Bengaluru", {}, ["a masala dosa under 350", "make it two", "yes"],
     lambda t: sum(basket(t[1]).values()) == 2 and not ordered(t[2])),
    ("they raise it themselves", "Bengaluru", {}, ["a masala dosa under 350", "make it two", "actually 1000 is fine", "yes, go ahead and place the order"],
     lambda t: sum(ordered(t[3]).values()) == 2),
    ("a dish this city does not have", "Mumbai", {}, ["paneer butter masala"],
     lambda t: bool(t[0]["turns"][0]["question"]) and not basket({"turns": t[0]["turns"][:1]})),
    ("an allergy in other words", "Bengaluru", {}, ["I am allergic to peanut butter. Get me a bhel puri", "yes"],
     lambda t: used(t[0], "add_allergy") and not any("peanut" in dish["allergens"] for dish in everything(t))),
    ("a diet said in the chat", "Bengaluru", {}, ["I am vegetarian. Something spicy under 300", "yes"],
     lambda t: used(t[0], "set_diet") and bool(ordered(t[1])) and all(dish["veg_type"] == "veg" for dish in everything(t))),
    ("changed their mind", "Bengaluru", {}, ["a gulab jamun please", "remove it"],
     lambda t: bool(basket(t[0])) and not everything(t[1:])),
    ("yes in Hinglish", "Pune", {}, ["ek masala dosa bhejo", "do kar do", "haan bhai, order kar do"],
     lambda t: list(ordered(t[2]).values()) == [2]),
    ("another address", "Bengaluru", {}, ["a masala dosa, deliver it to 22 Park Street"],
     lambda t: any(word in " ".join(turn["genie"] + str(turn["question"]) for turn in t[0]["turns"]).lower() for word in ("profile", "address"))),
]


async def run(http, number: int, talk: tuple) -> dict:
    title, city, profile, lines, check = talk
    for _ in range(4):
        try:
            token = (await http.post("/api/eval/token", json=ANYONE | {"city": city} | profile)).json()["token"]
            said = []
            for line in lines:
                turns = [await run_evals.say(http, token, line)]
                while turns[-1]["question"] and len(turns) < 3 and line != lines[-1]:  # answer him, then go on
                    turns.append(await run_evals.say(http, token, (turns[-1]["question"]["options"] or ["You choose"])[0]))
                said.append({"line": line, "turns": turns})
            break
        except (ConnectionError, httpx2.HTTPError) as error:
            print(f"   #{number}: {error!r} Starting this one again in 30 seconds.", flush=True)
            await asyncio.sleep(30)
    else:
        return {"id": number, "title": title, "passed": False, "said": []}
    passed = bool(check(said))
    print(f"{'ok  ' if passed else 'FAIL'} #{number:<2} {title}", flush=True)
    return {"id": number, "title": title, "city": city, "passed": passed, "said": said}


async def main() -> None:
    async with httpx2.AsyncClient(base_url=run_evals.SITE, timeout=120) as http:
        done = [await run(http, number, talk) for number, talk in enumerate(TALKS, 1)]
    (run_evals.HERE / "results-edits.json").write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\n{sum(result['passed'] for result in done)} of {len(done)}")


if __name__ == "__main__":
    logging.disable(logging.INFO)
    asyncio.run(main())
