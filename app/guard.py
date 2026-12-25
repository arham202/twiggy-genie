"""The safety rules: who may eat what.

Every path to an order (REST, MCP, Genie, group guests) calls blocked(), so an AI model
cannot talk its way around it.
"""

import re

from .spelling import closest


class Refusal(Exception):
    """A rule said no. The code is for programs, the message is for people and AI models.
    rule is the allergen or diet that blocked a dish."""

    def __init__(self, code: str, message: str, rule: str | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.rule = rule


BAD_INPUT = Refusal("BAD_INPUT", "This number is too large, or the text has a character that cannot be stored.")

# The only allergens the dataset has labels for.
LABELLED = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}

# "No onion, no garlic" is common in India. Only Jain-friendly dishes are known to be cooked without them.
NOT_IN_JAIN_FOOD = {"onion", "garlic"}

# What people call them, in English and Hindi, always in the singular. "nut" and "seafood" stand in two rows, so they mean both.
SYNONYMS = {
    "dairy": "milk, lactose, cheese, paneer, curd, dahi, yogurt, yoghurt, butter, ghee, cream, malai, khoya, buttermilk, chaas, lassi, whey, casein, doodh, दूध",
    "gluten": "wheat, maida, atta, suji, rava, semolina, barley, rye, celiac, coeliac, गेहूं",
    "soy": "soya, soybean, soya bean, soy milk, soya milk, tofu, सोया",
    "peanut": "peanut butter, groundnut, ground nut, moongfali, moongphali, mungfali, mungphali, monkey nut, nut, मूंगफली",
    "tree_nut": "treenut, nut, dry fruit, cashew, cashew nut, pine nut, kaju, almond, almond milk, badam, walnut, akhrot, pistachio, pista, hazelnut, pecan, काजू, बादाम",
    "egg": "anda, ande, mayo, mayonnaise, omelette, अंडा, अंडे",
    "shellfish": "shell fish, seafood, prawn, jhinga, shrimp, crab, lobster, crustacean, झींगा",
    "fish": "seafood, machli, machhli, मछली",
    "onion": "pyaz, pyaaz, प्याज",
    "garlic": "lahsun, lehsun, लहसुन",
    "coconut": "coconut milk, nariyal",
}
LABELS_OF: dict[str, set[str]] = {}
for _label, _names in SYNONYMS.items():
    for _name in [_label.replace("_", " "), *_names.split(", ")]:
        LABELS_OF.setdefault(_name, set()).add(_label)

NAME_WORDS = {word for name in LABELS_OF for word in name.split()}

# Words around an allergy that are not one: "severe nut allergy", "dairy products", "gluten free", "none".
NOT_ALLERGENS = re.compile(r"allerg\w*|intoleran\w*|sensitiv\w*|disease|severe|mild|product|item|food|free|oil|sauce|flour|cow|any|all|kind|type|of|to|"
                           r"the|with|without|no|non|not|none|nil|na|nothing|my|am|have|is|\w")

DIET_ALLOWS = {
    "veg": lambda dish: dish["veg_type"] == "veg",
    "jain": lambda dish: dish["veg_type"] == "veg" and dish["jain_friendly"],
    "eggetarian": lambda dish: dish["veg_type"] in ("veg", "egg"),
    "nonveg": lambda dish: True,
}

# Which diets are stricter than this one.
STRICTER = {"nonveg": {"eggetarian", "veg", "jain"}, "eggetarian": {"veg", "jain"}, "veg": {"jain"}, "jain": set()}


def normalise_allergens(phrases: list[str]) -> list[str]:
    """Turn "Peanuts", "lactose intolerant" or "milk and tree nuts" into the labels the dataset uses. The longest name counts
    first and only once, so "peanut butter" is not butter. "Penuts" is read as peanut. Before that, it was an unknown word and
    blocked nothing. What we do not know is kept as it is, and the user is asked about it."""
    found = set()
    for phrase in phrases:
        for part in re.split(r"[,;&/+\n]|\b(?:and|or|aur)\b", phrase.lower()):
            words = [re.sub(r"(?<=[^siu])s$", "", word) for word in re.split(r"[^\w\u0900-\u097F]+|_", part)]  # the range is Hindi
            words = [word for word in words if word and not NOT_ALLERGENS.fullmatch(word)]
            text = " ".join(word if word in NAME_WORDS else closest(word, NAME_WORDS) or word for word in words)
            for name in sorted(LABELS_OF, key=len, reverse=True):
                if f" {name} " in f" {text} ":
                    found |= LABELS_OF[name]
                    text = " ".join(f" {text} ".replace(f" {name} ", "  ").split())
            found.add(text.replace(" ", "_"))
    return sorted(found - {""})


def unlabelled(allergens: list[str]) -> list[str]:
    """Allergens we cannot check, because the restaurants never label them."""
    return [a for a in allergens if a not in LABELLED | NOT_IN_JAIN_FOOD]


def blocked(eater: dict, dish: dict) -> Refusal | None:
    """Why this person must not be given this dish, or None if it is fine."""
    for allergen in eater["allergens"]:
        # No label exists for things like fish, so the dish name is the best evidence we have.
        named = allergen not in LABELLED and allergen.replace("_", " ") in dish["name"].lower()
        if allergen in dish["allergens"] or named:
            return Refusal("ALLERGEN_BLOCKED", f"{dish['name']} contains {allergen}, which is on the allergy list.", allergen)
        if allergen in NOT_IN_JAIN_FOOD and not dish["jain_friendly"]:
            return Refusal("ALLERGEN_BLOCKED", f"{dish['name']} may contain {allergen}: only Jain-friendly dishes are known to be without it.", allergen)
    if not DIET_ALLOWS[eater["diet"]](dish):
        return Refusal("DIET_BLOCKED", f"{dish['name']} does not fit a {eater['diet']} diet.", eater["diet"])
    return None
