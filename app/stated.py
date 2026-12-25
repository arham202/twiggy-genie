"""What people plainly say about their food, read by code: "I'm vegetarian", "lactose intolerant", "no nuts", "deliver it to my office".

A small AI model once answered "Noted, you're vegetarian" and saved nothing, so no rule would have checked the next dish.
Better too few than too many: an assistant cannot take a rule back, and the AI still reads what is missed here.
"""

import re

from .guard import STRICTER, SYNONYMS, normalise_allergens

I_AM = r"\b(?:i ?a?m|i'm|i’m|we are|we're|we’re) (?:(?:a|an|also|strictly|pure) )*"
DIETS = {  # the first one that fits counts. "I'm veg today" is not a rule
    "eggetarian": rf"{I_AM}egg[ei]tarian\b|\b(?:veg|vegetarian)\b.*\b(?:but|and) (?:i )?(?:do |also )*eat eggs?\b|\b(?:don't|don’t|dont|do not|never|can't|can’t|cannot) eat (?:any )?(?:meat|non[- ]?veg)\b",
    "jain": rf"{I_AM}jain\b|\b(?:main|mai) jain (?:hoon|hun|hu)\b|मैं जैन (?:हूँ|हूं)",
    "veg": rf"{I_AM}(?:veg|vegetarian|vegan)\b(?! (?:today|tonight|on)\b)|\bi (?:only eat|eat only) (?:veg|vegetarian)\b"
           r"|\b(?:main|mai) (?:pure |shudh )?(?:veg|vegetarian|vegan) (?:hoon|hun|hu)\b|मैं (?:शुद्ध )?(?:शाकाहारी|वेज|वीगन) (?:हूँ|हूं)",
}
VEGAN = re.compile(rf"{I_AM}vegan\b|\b(?:main|mai) vegan\b|मैं वीगन", re.IGNORECASE)

# After "allergic to" any food counts. After "no" only these: "no paneer" and "no prawns" are about a dish, not about a person.
NAME = (r"(?:dairy|milk|lactose|gluten|wheat|soya?|peanut|groundnut|tree ?nut|nut|cashew|almond|kaju|badam|moongfali|moongphali|egg|anda|ande|shellfish|seafood"
        r"|onion|pyaa?z|garlic|la?e?hsun|दूध|मूंगफली|काजू|बादाम|अंडा|अंडे|प्याज|लहसुन|सोया)s?")
NAMES = rf"({NAME}(?:(?:\s*[,&/]\s*|\s+)(?:(?:and|or|aur|no|na|और|या)\s+)*{NAME})*)"
# After "no egg" comes the end or one of these. If "fried rice" comes, they mean the dish.
END = r"(?=\s*(?:$|[.,;!?)।]|(?:please|pls|tonight|today|but|under|within|for|so|because|something|products?|at all|ke|i|and|or)\b|के|वाल))"
NO = r"(?<!live )(?<!you )(?<!are )(?<!is )\b(?:no|without|avoid|minus|bina|(?:don't|don’t|dont|do not|can't|can’t|cant|cannot|can not|never) (?:eat|have|take|want|digest))"
ALLERGIES = [re.compile(pattern, re.IGNORECASE) for pattern in (
    r"(?<!not )(?<!longer )(?<!is )(?<!are )(?<!'s )(?<!’s )\ballergic to (.+?)(?=[.!?;]|$|\b(?:i|so|but|please|get|give|order|want|show|find|bring|suggest)\b)",
    r"\b(?:i|we)(?: have|'ve|’ve)(?: got)? (?!no\b)([\w ,]+?) allerg",
    r"\bmujhe ([\w ]+?) se allerg(?:y|ic)\b(?! nah)",
    r"मुझे (.+?) से (?:एलर्जी|एलर्जि)(?! नह)",
    r"(?<!not )(?<!is )(?<!are )(?<!'s )(?<!’s )\b(\w+)[ -]intoleran",
    rf"(?:{I_AM}|\bi have (?:a )?)(co?eliac)",
    rf"{NO} (?:any |the )?{NAMES}{END}",
    rf"बिना {NAMES}{END}",
    rf"\b{NAMES}[ -]free\b",
    rf"(?:^|\s){NAMES} (?:(?:nahi|nahin|mat)\b(?! (?:hai|hota|mil))|नहीं(?! है))",
)]
LIST = re.compile(r"\b(?:and|or|aur)\b|&")

# "Deliver it to my office". Not "to me", "to my home" or "at 8 pm".
ELSEWHERE = re.compile(
    r"\b(?:deliver|send|ship|bhej\w*)(?: (?:it|this|that|them|everything|(?:the|my) (?:order|food)))? (?:to (?!me\b|us\b|(?:my |the |our )?(?:home|house|saved|same|usual)\b)|at (?!\d|home|my home))\w"
    r"|\b(?!(?:ghar|mujhe|yahan|yaha)\b)\w+ (?:pe|par) (?:bhej|deliver)|\b(?:change|update|new|another|different) (?:(?:the|my|delivery) )*address\b", re.IGNORECASE)


def _only_allergens(text: str) -> set[str]:
    """The labels in "nuts and milk", but nothing for "paneer butter masala": that is a dish."""
    labels = set(normalise_allergens([text]))
    return labels if labels <= set(SYNONYMS) else set()


def stated_rules(text: str, user: dict) -> dict:
    """A diet or allergies that the user plainly states and that are not in the profile yet."""
    diet = next((diet for diet, pattern in DIETS.items() if re.search(pattern, text, re.IGNORECASE)), None)
    named = {"dairy", "egg"} if VEGAN.search(text) else set()
    for words in (found for pattern in ALLERGIES for found in pattern.findall(text)):
        head, _, rest = words.partition(",")
        # "soy, gluten and milk" is a list. In "peanuts, paneer please" the comma begins the order.
        named |= _only_allergens(words) if LIST.search(rest) else set()
        named |= {label for part in LIST.split(head) for label in _only_allergens(part)}
    return {"diet": diet if diet in STRICTER[user["diet"]] else None, "allergens": sorted(named - set(user["allergens"]))}


def names_another_address(text: str, user: dict) -> bool:
    return bool(ELSEWHERE.search(text)) and user["address"].split(",")[0].lower() not in text.lower()
