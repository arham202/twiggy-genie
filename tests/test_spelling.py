"""Found by the user: "briyani" on the menu page found nothing. And then, worse: "penuts" as an allergy blocked nothing."""

import json
from pathlib import Path

import pytest

from app.guard import NAME_WORDS, blocked, normalise_allergens
from app.spelling import closest

DISHES = json.loads((Path(__file__).parent.parent / "data/dishes.json").read_text(encoding="utf-8"))
pytestmark = pytest.mark.anyio
MENU_WORDS = {word.lower().removesuffix("s") for dish in DISHES for word in dish["name"].split(" (")[0].split()}


def typos(word: str) -> set[str]:
    """Two letters swapped, one doubled, or one left out, but never the first one."""
    swapped = {word[:i] + word[i + 1] + word[i] + word[i + 2:] for i in range(1, len(word) - 1)}
    return swapped | {word[:i] + word[i] + word[i:] for i in range(1, len(word))} | {word[:i] + word[i + 1:] for i in range(1, len(word))}


def test_typos_in_every_word_we_know():
    """About 1,300 typos. Those in an allergy have to lead to the same label: "yogutr" may be read as yoghurt instead of yogurt."""
    def understood(words, same):
        tried = [(typo, word) for word in words if len(word) > 4 and word.isascii() for typo in typos(word) - words]
        return sum(same(typo, word) for typo, word in tried) / len(tried)

    assert understood(MENU_WORDS, lambda typo, word: closest(typo, MENU_WORDS) == word) > 0.98
    assert understood(NAME_WORDS, lambda typo, word: normalise_allergens([typo]) == normalise_allergens([word])) > 0.98


# Real food, not on any menu here. Reading "carrot" as akhrot (walnut) would be wrong, and so would "pasta" as pista.
@pytest.mark.parametrize("known", [MENU_WORDS, NAME_WORDS])
def test_other_food_is_not_a_typo(known):
    foods = """pizza burger pasta cake naan roti samosa kebab momo lassi tea coffee cheese kadhi pulao soup sandwich fries sushi noodle halwa kulfi
        jalebi carrot corn mushroom mustard sesame celery lupin kiwi tomato potato pea lentil chickpea beef pork salmon tuna squid honey garam
        cumin coriander ginger mango banana apple grape coconut spinach onion oat rye maize ragi besan hing til yeast chilli salt sugar"""
    assert {word: closest(word, known) for word in foods.split() if word not in known and closest(word, known)} == {}


@pytest.mark.parametrize("typed, label", [
    ("penuts", "peanut"), ("peanutt", "peanut"), ("peenut allergy", "peanut"), ("diary", "dairy"), ("lactos", "dairy"), ("glutten", "gluten"),
    ("shelfish", "shellfish"), ("prawnz", "shellfish"), ("cashwe nuts", "tree_nut"), ("almnds", "tree_nut"), ("eggz", "egg"), ("soyaa", "soy"),
    ("mungfalee", "peanut"), ("kajoo", "tree_nut"), ("onoin", "onion"), ("garlick", "garlic"),
])
def test_a_misspelled_allergy_still_protects(typed, label):
    assert label in normalise_allergens([typed])


def test_nobody_with_a_misspelled_allergy_gets_peanuts():
    eater = {"diet": "nonveg", "allergens": normalise_allergens(["penuts"])}
    assert all(blocked(eater, dish) for dish in DISHES if "peanut" in dish["allergens"])


# "Chennai" has open restaurants for most cuisines. Each of these found nothing before.
@pytest.mark.parametrize("city, typed, dish", [
    ("Hyderabad", "briyani", "Biryani"), ("Hyderabad", "biriyani", "Biryani"), ("Hyderabad", "chiken briyani", "Chicken Biryani"),
    ("Hyderabad", "bir", "Biryani"), ("Hyderabad", "idly", "Idli"), ("Hyderabad", "masala dhosa", "Masala Dosa"), ("Hyderabad", "wada", "Vada"),
    ("Hyderabad", "बिरयानी", "Biryani"), ("Hyderabad", "मसाला डोसा", "Masala Dosa"), ("Hyderabad", "shrimp", "Prawn"),
    ("Mumbai", "panipuri", "Pani Puri"), ("Mumbai", "gol gappa", "Pani Puri"), ("Mumbai", "friedrice", "Fried Rice"),
    ("Mumbai", "veg hakka nodles", "Veg Hakka Noodles"), ("Mumbai", "पानी पूरी", "Pani Puri"), ("Mumbai", "Pav-Bhaji!!", "Pav Bhaji"),
])
async def test_the_menu_understands_what_people_type(shopper, city, typed, dish):
    found = await (await shopper(city=city)).call("search_restaurants", query=typed)
    assert found["exact_match"] and all(dish in d["name"] for r in found["restaurants"] for d in r["matching_dishes"])


async def test_a_correction_is_never_silent(shopper):
    someone = await shopper(city="Hyderabad")
    found = await someone.call("search_restaurants", query="chiken briyani")
    assert found["read_as"] == "chicken biryani" and "'chicken biryani'" in found["note"]
    assert (await someone.call("search_restaurants", query="chicken biryani"))["read_as"] is None


async def test_close_is_not_the_same_as_any_dish(shopper):
    someone = await shopper(city="Hyderabad")  # no open restaurant there has Chinese or North Indian food
    for query in ("veg hakka noodles", "north indian", "pizza", "veg pizza"):
        found = await someone.call("search_restaurants", query=query)
        assert found["restaurants"] == [] and not found["exact_match"] and "South Indian from" in found["note"]


async def test_a_misspelled_exclusion_finds_nothing(shopper):
    for query in ("witout peanuts", "बिना प्याज"):
        assert (await (await shopper()).call("search_restaurants", query=query))["restaurants"] == []
