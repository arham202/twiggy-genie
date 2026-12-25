"""People do not spell like a menu: "briyani", "panner", "idly", "penuts". The search and the allergy list both use this."""

import re
from difflib import SequenceMatcher

# Indian words have many spellings in Latin letters. These pairs sound the same: idly and idli, wada and vada, poori and puri.
SAME_SOUND = [("ee", "i"), ("ea", "i"), ("oo", "u"), ("y", "i"), ("w", "v"), ("ph", "f"), ("ck", "k"), ("z", "s")]
SILENT_H = re.compile(r"(?<=[bcdgkpst])h")  # dhosa, sambhar
DOUBLED = re.compile(r"(.)\1+")             # panneer, daal
CLOSE = 0.8

# Real food that only looks like a word of ours: carrot is not akhrot (walnut), corn is not a corner. Found by trying 250 foods.
NOT_A_TYPO = set("carrot salmon hing white pasta pizza puran sandesh thandai anjeer khajur mustard corn chickpea coriander fries kadhi cheese thai kimchi "
                 "besan chana chaap chapati chaas hariyali "
                 "point points heart cause cases daily dirty began whats".split())


def _sound(word: str) -> str:
    for spelled, simple in SAME_SOUND:
        word = word.replace(spelled, simple)
    return DOUBLED.sub(r"\1", SILENT_H.sub("", word))


def closest(word: str, known) -> str | None:
    """The known word that was probably meant, or None. Short words need the same sound: "tea" is not "pea"."""
    if word in NOT_A_TYPO:
        return None
    def alike(a: str, b: str) -> float:
        return SequenceMatcher(None, a, b).ratio()

    likeness = {other: max(alike(word, other), alike(_sound(word), _sound(other))) for other in known}
    best = max(sorted(likeness), key=likeness.get, default=None)
    return best if best and likeness[best] >= (CLOSE if len(word) > 3 else 1) else None
