"""The safety rules and delivery sums, checked without a database."""

import json
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

import pytest

from app.delivery import distance_km, eta_minutes, status_at
from app.guard import LABELLED, LABELS_OF, blocked, normalise_allergens, unlabelled

DISHES = json.loads((Path(__file__).parent.parent / "data/dishes.json").read_text(encoding="utf-8"))


def test_every_dish_against_every_diet_and_allergy():
    """All 3,000 dishes, 4 diets, and every combination of up to two allergies."""
    allergy_sets = [set(c) for size in range(3) for c in combinations(sorted(LABELLED), size)]
    for dish in DISHES:
        fits = {
            "veg": dish["veg_type"] == "veg",
            "jain": dish["veg_type"] == "veg" and dish["jain_friendly"],
            "eggetarian": dish["veg_type"] != "nonveg",
            "nonveg": True,
        }
        for diet, diet_ok in fits.items():
            for allergies in allergy_sets:
                safe = diet_ok and not allergies & set(dish["allergens"])
                assert (blocked({"diet": diet, "allergens": list(allergies)}, dish) is None) == safe, (dish["id"], diet, allergies)


def test_dataset_uses_only_known_allergens():
    assert {allergen for dish in DISHES for allergen in dish["allergens"]} == LABELLED


def test_everyday_allergy_words():
    assert normalise_allergens(["Peanuts", "tree nuts", "Tree-Nut", "MILK", "eggs"]) == ["dairy", "egg", "peanut", "tree_nut"]
    assert normalise_allergens(["nuts"]) == ["peanut", "tree_nut"]
    assert normalise_allergens(["", "  "]) == []


@pytest.mark.parametrize("phrase, labels", [
    ("peanut allergy", "peanut"), ("severe nut allergy", "peanut tree_nut"), ("I am allergic to peanuts", "peanut"), ("nut-free", "peanut tree_nut"),
    ("peanut butter", "peanut"), ("peanut oil", "peanut"), ("moongphali", "peanut"), ("soy milk", "soy"), ("almond milk", "tree_nut"), ("butter", "dairy"),
    ("lactose intolerant", "dairy"), ("dairy products", "dairy"), ("cow's milk", "dairy"), ("cheese", "dairy"), ("ghee", "dairy"), ("Paneer", "dairy"),
    ("celiac disease", "gluten"), ("wheat flour", "gluten"), ("maida", "gluten"), ("soybean", "soy"), ("soy sauce", "soy"), ("tofu", "soy"),
    ("kaju", "tree_nut"), ("cashew nuts", "tree_nut"), ("treenuts", "tree_nut"), ("hazelnuts", "tree_nut"), ("anda", "egg"), ("मूंगफली", "peanut"),
    ("shell fish", "shellfish"), ("crustaceans", "shellfish"), ("jhinga", "shellfish"), ("seafood", "fish shellfish"), ("pyaz", "onion"),
    ("peanuts and tree nuts", "peanut tree_nut"), ("peanut, dairy & egg", "dairy egg peanut"), ("milk aur anda", "dairy egg"), ("sesame peanut", "peanut sesame"),
    ("black pepper", "black_pepper"), ("citrus", "citrus"), ("none", ""), ("No allergies", ""), ("n/a", ""), ("nil", ""),
])
def test_allergies_the_way_people_say_them(phrase, labels):
    """Found by a tester: with "peanut butter" as the allergy, a dish with peanuts could be ordered."""
    assert normalise_allergens([phrase]) == labels.split()


def test_no_dish_name_knows_more_than_its_label():
    """ "Paneer" now means dairy. That is only safe if every dish with paneer in its name is labelled dairy."""
    for dish in DISHES:
        for word in dish["name"].lower().split():
            assert LABELS_OF.get(word, set()) <= {*dish["allergens"], "fish"}, dish


def test_allergy_without_a_label_falls_back_to_the_dish_name():
    fish_fry = next(dish for dish in DISHES if dish["name"] == "Fish Fry")
    assert fish_fry["allergens"] == []
    assert blocked({"diet": "nonveg", "allergens": ["fish"]}, fish_fry)
    assert unlabelled(["fish", "peanut"]) == ["fish"]


def test_no_onion_leaves_only_jain_friendly_dishes():
    """No restaurant labels onion or garlic. Genie promised a dish without them, and it was true only by luck."""
    for dish in DISHES:
        for word in ("onion", "garlic"):
            assert bool(blocked({"diet": "nonveg", "allergens": [word]}, dish)) == (not dish["jain_friendly"])
    assert unlabelled(["garlic", "onion"]) == []


def test_eta_is_cooking_plus_travel():
    assert eta_minutes(20, 0) == 20
    assert eta_minutes(20, 10) == 51  # 10 km is 13 km by road, about 31 minutes at 25 km/h
    assert 9 < distance_km(12.97, 77.59, 13.06, 77.59) < 11


def test_order_status_follows_the_clock():
    start = datetime(2026, 12, 23, tzinfo=timezone.utc)
    order = {"placed_at": start, "cancelled_at": None}
    seen = [status_at(order, start + timedelta(seconds=s)) for s in (-1, 0, 29, 30, 149, 150, 269, 270, 389, 390, 99999)]
    assert seen == ["PLACED", "PLACED", "PLACED", "ACCEPTED", "ACCEPTED", "PREPARING", "PREPARING", "OUT_FOR_DELIVERY",
                    "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERED"]
    assert status_at(order | {"cancelled_at": start}, start) == "CANCELLED"
