"""Find candidate codes for a test name."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import zip_longest

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import CodeEntry
from . import specimen as specimens
from . import units
from .text import tokens
from .vectors import vector_search

# Words that say nothing about which test it is.
_STOP = {"the", "of", "in", "and", "or", "by", "for", "a", "an", "to", "level", "levels", "result", "test"}


def query_words(name: str, specimen: str | None = None) -> list[str]:
    words = [w for w in tokens(f"{name} {specimen or ''}") if w not in _STOP]
    return list(dict.fromkeys(words))[:12]


def keyword_search(db: Session, code_set_id: str, name: str, specimen: str | None = None, limit: int = 50) -> list[tuple[int, float]]:
    """(entry id, score), best first. Any matching word counts, and rarer words count more.

    ts_rank alone treats "total" and "ferritin" as equally telling, so each word is weighted by its rarity (IDF).
    """
    words = query_words(name, specimen)
    if not words:
        return []
    total = db.scalar(text("SELECT entry_count FROM code_sets WHERE id = :s"), {"s": code_set_id}) or 1
    weights = {}
    for w in words:
        n = db.scalar(text("SELECT count(*) FROM code_entries WHERE code_set_id = :s AND search @@ to_tsquery('simple', :w)"),
                      {"s": code_set_id, "w": w})
        if n:
            weights[w] = math.log(1 + total / n)
    if not weights:
        return []
    params: dict = {"s": code_set_id, "k": limit, "any": " | ".join(weights)}
    parts = []
    for i, (w, idf) in enumerate(weights.items()):
        params |= {f"w{i}": w, f"i{i}": idf}
        # Normalisation 1 divides by the log of the length, so a long list of synonyms isn't an advantage.
        parts.append(f":i{i} * ts_rank('{{0.1,0.2,0.4,1.0}}', search, to_tsquery('simple', :w{i}), 1)")
    rows = db.execute(text(
        f"SELECT id, {' + '.join(parts)} AS score FROM code_entries "
        "WHERE code_set_id = :s AND search @@ to_tsquery('simple', :any) ORDER BY score DESC, id LIMIT :k"), params)
    return [(r.id, float(r.score)) for r in rows]


@dataclass(frozen=True)
class Weights:
    """How far each check moves a candidate, relative to the best search score (1.0). Set on the development split."""

    wrong_specimen: float = 1.0
    wrong_unit: float = 1.0
    not_a_spot_sample: float = 0.2  # 24-hour collections and the like
    challenge: float = 0.1  # "^post", "^corrected for" and other qualifiers
    common: float = 0.7  # the most common test; falls to 0 for rare ones


def rerank(entries: list[tuple[CodeEntry, float]], unit: str | None, specimen: str | None,
           w: Weights = Weights()) -> list[tuple[CodeEntry, float]]:
    """Reorder candidates using what code can check: unit, specimen and how common the test is."""
    best = max((score for _, score in entries), default=1.0) or 1.0
    out = []
    for e, score in entries:
        s = score / best
        right_specimen, right_unit = specimens.fits(specimen, e.specimen), units.fits(unit, e.property, e.units)
        if right_specimen is False:
            s -= w.wrong_specimen
        elif right_specimen is None and specimen:
            s -= w.wrong_specimen / 4
        if right_unit is not None:
            s += w.wrong_unit / 4 if right_unit else -w.wrong_unit
        s -= w.not_a_spot_sample * (e.timing != "Pt") + w.challenge * ("^" in e.component)
        if e.rank:
            s += w.common * (1 - math.log(e.rank) / math.log(20_000))
        out.append((e, s))
    return sorted(out, key=lambda pair: (-pair[1], pair[0].code))


def spread(found: list[tuple[int, float]]) -> list[tuple[int, float]]:
    """Scores from 0 to 1. Similarities sit in a narrow band, so the checks would otherwise drown them out."""
    low, high = min((s for _, s in found), default=0.0), max((s for _, s in found), default=1.0)
    return [(i, (s - low) / ((high - low) or 1)) for i, s in found]


def alternate(*lists: list) -> list:
    """Best of each in turn, without repeats, so each method gets half of the places the model sees."""
    return list(dict.fromkeys(x for place in zip_longest(*lists) for x in place if x is not None))


def candidates(db: Session, code_set_id: str, name: str, unit: str | None = None, specimen: str | None = None,
               limit: int = 20, pool: int = 200) -> list[CodeEntry]:
    """The best codes by name, then checked against the unit and specimen. Uses both searches when both are set up."""
    found = [keyword_search(db, code_set_id, name, specimen, pool),
             spread(vector_search(db, code_set_id, name, specimen, pool))]
    ids = {i for hits in found for i, _ in hits}
    entries = {e.id: e for e in db.scalars(select(CodeEntry).where(CodeEntry.id.in_(ids)))}
    return alternate(*([e for e, _ in rerank([(entries[i], s) for i, s in hits], unit, specimen)] for hits in found))[:limit]
