"""The safety rules: who may eat what.

Every path to an order (REST, MCP, Genie, group guests) calls blocked(), so an AI model
cannot talk its way around it.
"""


class Refusal(Exception):
    """A rule said no. The code is for programs, the message is for people and AI models.
    rule is the allergen or diet that blocked a dish."""

    def __init__(self, code: str, message: str, rule: str | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.rule = rule


# The only allergens the dataset has labels for.
LABELLED = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}

# "No onion, no garlic" is common in India. Only Jain-friendly dishes are known to be cooked without them.
NOT_IN_JAIN_FOOD = {"onion", "garlic"}

# What people call them. Keys are singular, because normalise_allergens() drops a final "s".
SYNONYMS = {
    "milk": ["dairy"],
    "lactose": ["dairy"],
    "wheat": ["gluten"],
    "soya": ["soy"],
    "groundnut": ["peanut"],
    "nut": ["peanut", "tree_nut"],
    "cashew": ["tree_nut"],
    "almond": ["tree_nut"],
    "walnut": ["tree_nut"],
    "pistachio": ["tree_nut"],
    "prawn": ["shellfish"],
    "shrimp": ["shellfish"],
    "crab": ["shellfish"],
    "seafood": ["shellfish", "fish"],
}

DIET_ALLOWS = {
    "veg": lambda dish: dish["veg_type"] == "veg",
    "jain": lambda dish: dish["veg_type"] == "veg" and dish["jain_friendly"],
    "eggetarian": lambda dish: dish["veg_type"] in ("veg", "egg"),
    "nonveg": lambda dish: True,
}


def normalise_allergens(words: list[str]) -> list[str]:
    """Turn "Peanuts", "tree nuts" or "milk" into the labels the dataset uses."""
    found = set()
    for word in words:
        key = " ".join(word.lower().replace("_", " ").replace("-", " ").split()).removesuffix("s")
        found.update(SYNONYMS.get(key, [key.replace(" ", "_")]))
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
