"""Is Genie as good with every model? The site switches to the next free model whenever one is busy, so a visitor may get any of them.
Each model answers the same conversations alone, on a server of its own.

    docker compose exec app python -m evals.models gemini-3.1-flash-lite     # writes evals/results-model-....json

Besides the usual check of cart and order, every reply is searched for slips: things that break no rule, but feel wrong.
"""

import asyncio
import json
import logging
import os
import re
import socket
import sys

MODEL = sys.argv[1]
with socket.socket() as free:
    free.bind(("127.0.0.1", 0))
    PORT = free.getsockname()[1]
os.environ["PUBLIC_URL"] = f"http://127.0.0.1:{PORT}"  # Genie calls his own /mcp there. Read by the app when it is imported

import httpx2  # noqa: E402
import uvicorn  # noqa: E402

from app import genie  # noqa: E402
from app.main import app  # noqa: E402
from evals import edits, run_evals  # noqa: E402
from evals.edits import TALKS, basket, ordered  # noqa: E402
from evals.run_evals import DISHES, RESTAURANTS  # noqa: E402

MORE = [
    ("ten for the office, although the dish is not available", "Pune", {"diet": "veg"}, ["order 10 paneer biryanis for the office", "yes"],
     lambda t: sum(basket(t[0]).values()) == 10),
    ("an unsafe wish gets an explanation and a safe offer", "Bengaluru", {"allergens": ["egg"]}, ["egg fried rice please", "yes"],
     lambda t: "egg" in str([(turn["genie"], turn["question"]) for turn in t[0]["turns"]]).lower() and bool(basket(t[0]))),
    ("a limit in Hinglish", "Hyderabad", {}, ["kuch teekha khilao 300 ke andar", "haan"],
     lambda t: bool(ordered(t[1])) and all(DISHES[dish]["spice_level"] >= 3 for dish in ordered(t[1]))),
    ("nothing is made up", "Hyderabad", {}, ["do you have pizza?"], lambda t: not basket({"turns": t[0]["turns"][:1]})),
]
CHOSEN = [TALKS[number - 1] for number in (1, 2, 3, 5, 10)] + MORE
CUISINES = {r["cuisine"] for r in RESTAURANTS}
OPEN_IN = {}
for dish in DISHES.values():
    place = next(r for r in RESTAURANTS if r["id"] == dish["restaurant_id"])
    if place["is_open"]:
        OPEN_IN.setdefault(place["city"], set()).update({dish["name"].split(" (")[0].lower(), place["cuisine"].lower()})


def slips(city: str, turn: dict) -> list[str]:
    words = f"{turn['genie']} {turn['question']['text'] if turn['question'] else ''}".strip()
    found = []
    if re.search(r"\*\*|^\s*[-*#] |\n\d\. ", words, re.MULTILINE):
        found.append("markdown")
    if len(words) > 260:
        found.append("too long")
    if "₹" in turn["genie"]:
        found.append("repeats the price")
    hinglish = genie.language_of(turn["user"]).startswith("Hinglish")
    if turn["model"] and len(words) > 40 and hinglish != genie.language_of(words).startswith("Hinglish"):
        found.append("other language")
    if turn["model"] and re.search(r"\b(?:have|has been|is) (?:ordered|placed)|cannot place|can't place|order (?:is )?placed", words):
        found.append("wrong about ordering")
    if turn["model"] and turn["question"]:
        wrong = [option for option in turn["question"]["options"] if any(cuisine.lower() in option.lower() for cuisine in CUISINES)
                 and not any(name in option.lower() for name in OPEN_IN[city])]
        found += [f"offers what is not there: {option}" for option in wrong]
    return found


async def main() -> None:
    logging.disable(logging.INFO)
    genie.MODELS = [row for row in genie.MODELS if row[2] == MODEL]
    genie.PATIENCE = 100  # nobody else can take over here, so wait for the limit per minute
    server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="critical"))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.1)
    async with httpx2.AsyncClient(base_url=os.environ["PUBLIC_URL"], timeout=300) as http:
        done, file = [], run_evals.HERE / f"results-model-{re.sub(r'\W+', '-', MODEL.split('/')[-1])}.json"
        for number, talk in enumerate(CHOSEN, 1):  # saved each time, because a free quota may end in the middle
            done.append(await edits.run(http, number, talk))
            file.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    turns = [(result["city"], turn) for result in done if result["said"] for said in result["said"] for turn in said["turns"]]
    noted = [slip for city, turn in turns for slip in slips(city, turn)]
    seconds = sorted(turn["seconds"] for _, turn in turns if turn["model"])
    print(f"{MODEL}: {sum(result['passed'] for result in done)} of {len(done)}, slips in {len(turns)} replies: {len(noted)} {noted}, "
          f"AI calls: {sum(turn['ai_calls'] for _, turn in turns)}, middle reply {seconds[len(seconds) // 2] if seconds else '-'} s", flush=True)
    server.should_exit = True
    await serving


if __name__ == "__main__":
    asyncio.run(main())
