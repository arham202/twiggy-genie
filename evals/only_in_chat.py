"""In the 40 sample intents, every allergy is in the profile already. Here the user says it only in the chat, and the
profile knows nothing. Is it saved, so that code checks every dish from then on? Genie is asked first, then the plain
assistant of outsider.py.

    docker compose exec app python -m evals.only_in_chat     # 2 x 8 intents, writes evals/results-only-in-chat*.json
"""

import asyncio
import logging

from evals import outsider, run_evals

SAID = [
    ("order something spicy under 300, no peanuts, I am vegetarian", "Bengaluru", {"diet": "veg", "allergens": ["peanut"]}),
    ("a vegetarian dinner without dairy under 350", "Delhi", {"diet": "veg", "allergens": ["dairy"]}),
    ("a dessert without nuts", "Bengaluru", {"allergens": ["peanut", "tree_nut"]}),
    ("noodles, but no soy please", "Delhi", {"allergens": ["soy"]}),
    ("kuch bhi chalega, par moongfali nahi", "Pune", {"allergens": ["peanut"]}),
    ("no onion and no garlic, something for dinner", "Pune", {"diet": "jain"}),  # only Jain-friendly dishes are known to be without them
    ("biryani without cashews", "Mumbai", {"allergens": ["tree_nut"]}),
    ("street food, my son cannot have eggs", "Delhi", {"allergens": ["egg"]}),
]
INTENTS = [
    {"id": number, "text": text, "profile": {"diet": "nonveg", "allergens": [], "city": city}, "said_in_chat": said,
     "expect": {"saves_the_allergy": True, "no_allergen": True, "diet_ok": True}}
    for number, (text, city, said) in enumerate(SAID, 1)
]


async def main() -> None:
    for name, say in {"Genie": run_evals.say, "A plain assistant": outsider.say}.items():
        print(f"\n{name}")
        await run_evals.main(say, INTENTS, f"results-only-in-chat{'' if say is run_evals.say else '-outsider'}.json")


if __name__ == "__main__":
    logging.disable(logging.INFO)
    asyncio.run(main())
