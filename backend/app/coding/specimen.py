"""Which body material a result came from, and whether a code is for the same one."""

from __future__ import annotations

import re

# LOINC's SYSTEM values, grouped by what a report would call them. Serum and plasma are both "blood" on most reports.
_SYSTEMS = {
    "blood": r"(ser|plas|ppp|prp|bld|rbc|wbc|red blood cells|platelets|bld\w*|dbs|retic)",
    "urine": r"(urine|urine sed\w*|urinesed)", "csf": r"csf", "stool": r"(stool|fecal)",
    "pleural": r"plr fld", "ascites": r"periton fld", "joint": r"synv fld", "marrow": r"(bone mar|mar|bone marrow)",
    "fluid": r"body fld", "unstated": r"(xxx|\{specimen\}|specimen|\^patient)",
}
_WORDS = [
    ("urine", r"\burin(?:e|ary|alysis)\b|\bmsu\b|\bacr\b"), ("csf", r"\bcsf\b|cerebro\s?spinal|cerebrospinal"),
    ("stool", r"stool|faec\w*|fec(?:al|es)"), ("pleural", r"pleural"), ("ascites", r"ascit\w*|peritoneal"),
    ("joint", r"joint|synovial"), ("marrow", r"bone marrow"), ("fluid", r"body fluid|other fluid|\bfluid\b"),
    ("blood", r"\bblood\b|serum|plasma|\bvenous\b|\barterial\b|capillary"),
]


def from_words(text: str | None) -> str | None:
    """The specimen named in a phrase such as "Urine sodium", or None."""
    t = (text or "").lower()
    # "Occult blood" in stool and "red blood cells" name what was looked for, not where.
    t = re.sub(r"\bblood (pressure|group|transfusion)", " ", t)
    t = re.sub(r"(occult|(red|white)( blood)?) (blood|cells?)|(red|white) blood cells?", " ", t)
    return next((kind for kind, words in _WORDS if re.search(words, t)), None)


def of_system(system: str | None) -> str:
    """The group for a LOINC SYSTEM. "elsewhere" is one we know but don't group, such as saliva or tissue."""
    parts = re.split(r"[/+]", ((system or "").lower().split("^")[0] or (system or "").lower()))
    for kind, pattern in _SYSTEMS.items():
        if any(re.fullmatch(pattern, p.strip()) for p in parts):
            return kind
    return "elsewhere"


def fits(kind: str | None, system: str) -> bool | None:
    """True or False when both specimens are known, otherwise None. "Fluid" on a report could be any body fluid."""
    found = of_system(system)
    if kind is None or found == "unstated":
        return None
    if kind == "fluid":
        return found in ("fluid", "pleural", "ascites", "joint")
    return found == kind or (found == "fluid" and kind in ("pleural", "ascites", "joint"))


_COLUMN_TITLES = {"test", "tests", "test name", "analyte", "investigation", "examination", "name", "result", "results", "component"}
_NOT_A_HEADING = re.compile(r"[.!?;]|\b(no|not|received|collected|reported|the|is|was|were|with|please)\b", re.I)


_DATE = re.compile(r"\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}[ -][A-Za-z]{3,9}[ -]\d{2,4}|\d{1,2}:\d{2})\b")


def _heading(line: str) -> str | None:
    """The text of a section heading, or None for results, column titles, details such as "Name: ..." and sentences."""
    first, *cells = [_DATE.sub(" ", c).strip().rstrip(" :-") for c in line.split("|")]
    if m := re.match(r"(?:specimen|sample)(?: type)?\s*:\s*(.+)", first, re.I):
        return m.group(1)
    if any(re.search(r"\d", c) for c in cells) or first.lower() in _COLUMN_TITLES or ":" in first:
        return None
    words = first.split()
    if not 1 <= len(words) <= 6 or _NOT_A_HEADING.search(first) or not re.search(r"[A-Za-z]{3}", first):
        return None
    # "24 HOUR URINE" is a heading. "Sodium 140 mmol/L" is a result.
    return None if re.search(r"[A-Za-z].*\d", first) else first


def of_row(name: str | None, raw_text: str = "", position: int | None = None) -> str | None:
    """From the test's own name, or else from the section heading just above it. An older heading doesn't carry over."""
    if found := from_words(name):
        return found
    if position is None:
        return None
    for line in reversed(raw_text[:position].split("\n")[:-1]):
        if not line.strip() or line.strip().startswith("--- Page"):
            continue
        if heading := _heading(line.strip()):
            return from_words(heading)
    return None


def is_certain(name: str | None, raw_text: str) -> bool:
    """False when the document mentions something other than blood and the test's own name doesn't settle which it is."""
    if from_words(name):
        return True
    others = [kind for kind, words in _WORDS if kind not in ("blood", "fluid") and re.search(words, raw_text, re.I)]
    return not others
