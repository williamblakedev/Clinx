"""Normalise test names the same way when a code set is indexed and when it is searched."""

from __future__ import annotations

import re
import unicodedata

# British to American spelling, because LOINC is written in American English.
_SPELLING = [
    (r"haem", "hem"), (r"aemi", "emi"), (r"leuco", "leuko"), (r"oestr", "estr"), (r"sulph", "sulf"),
    (r"foet", "fet"), (r"faec", "fec"), (r"caes", "ces"), (r"caerulo", "cerulo"), (r"thyroxin\b", "thyroxine"),
]
_GREEK = {"α": "alpha ", "β": "beta ", "ß": "beta ", "γ": "gamma ", "δ": "delta ", "κ": "kappa ", "λ": "lambda "}
_WORD = re.compile(r"[a-z]+\d+[a-z]*|\d+[a-z]+\d*|[a-z]+|\d+")


def tokens(text: str | None) -> list[str]:
    """Lower-case words, in order. "Free T4" gives ["free", "t4"], "HbA1c" gives ["hba1c"]."""
    t = (text or "").lower().replace("µ", "u").replace("μ", "u")
    for letter, name in _GREEK.items():
        t = t.replace(letter, name)
    for pattern, american in _SPELLING:
        t = re.sub(pattern, american, t)
    # Join initials and hyphenated short codes: "C.R.P." -> "crp", "T-4" -> "t4", "B-12" -> "b12".
    t = re.sub(r"\b(?:[a-z]\.){2,}", lambda m: m.group().replace(".", "") + " ", t)
    t = re.sub(r"\b([a-z]{1,2})-(\d{1,3})\b", r"\1\2", t)
    words = []
    for w in re.findall(r"[a-z0-9]+", t):
        words += [w] if len(w) <= 8 else (_WORD.findall(w) or [w])
    return words


def exact_key(text: str | None) -> str:
    """For reusing a decision: only case, spacing and look-alike characters are ignored. CD4+ is not CD4-."""
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def normalise(text: str | None) -> str:
    return " ".join(tokens(text))
