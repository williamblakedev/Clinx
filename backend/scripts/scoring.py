"""Compare extracted records with the truth, row by row.

Rows are matched by test, value and date, never by position, so one extra row can't make every later row look
wrong. Two numbers matter most: the silent error rate (of the values that skipped review, how many are wrong)
and coverage (how many skipped review). Neither means much without the other.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field

from app.pipeline.evidence import find_dates, name_key, same_date, unit_key
from app.schemas import ClinicalRecord, FieldValue, field_routing_flags

DEMOGRAPHICS = ("subject_id", "age", "sex", "date_of_birth")
VITAL_FIELDS = ("type", "value", "unit", "date")
LAB_FIELDS = ("test_name", "value", "unit", "reference_range", "date")
_SEXES = {"f": "f", "female": "f", "woman": "f", "girl": "f", "m": "m", "male": "m", "man": "m", "boy": "m"}
_FILLER_WORDS = {"serum", "plasma", "blood", "level", "the", "count"}


def _words(name: str | None) -> frozenset[str]:
    words = frozenset(re.findall(r"[a-z0-9]+|%", name_key(name)))
    return words - _FILLER_WORDS or words


def _same_value(truth: str, got: str) -> bool:
    def parts(value: str):
        text = re.sub(r"\s+", " ", value.strip().lower()).replace("≤", "<=").replace("≥", ">=")
        if pair := re.fullmatch(r"(\d+(?:\.\d+)?) ?/ ?(\d+(?:\.\d+)?) ?([a-z].*)?", text):
            return (float(pair[1]), float(pair[2])), unit_key(pair[3])
        if number := re.fullmatch(r"([<>]=?)? ?(-?\d[\d,]*(?:\.\d+)?)(?: ?([a-z%°].*))?", text):
            return (number[1] or "", float(number[2].replace(",", ""))), unit_key(number[3])
        return re.sub(r" ?([/:-]) ?", r"\1", text), ""

    (a, unit_a), (b, unit_b) = parts(truth), parts(got)
    return a == b and (not unit_a or not unit_b or unit_a == unit_b)


def same(kind: str, truth: str | None, got: str | None) -> bool:
    """Whether `got` means the same as `truth` for this kind of field, however it is written."""
    if not (truth or "").strip() or not (got or "").strip():
        return not (truth or "").strip() and not (got or "").strip()
    if kind in ("date", "date_of_birth"):
        return same_date(truth, got) or (not find_dates(truth) and truth.strip().lower() == got.strip().lower())
    if kind in ("test_name", "type"):
        return _words(truth) == _words(got)
    if kind == "unit":
        return unit_key(truth) == unit_key(got)
    if kind == "sex":
        a, b = truth.strip().lower(), got.strip().lower()
        return _SEXES.get(a, a) == _SEXES.get(b, b)
    if kind == "reference_range":
        return re.sub(r"[\s()\[\]]|ref", "", truth.lower()) == re.sub(r"[\s()\[\]]|ref", "", got.lower())
    return _same_value(truth, got)


def match_rows(truth: list, got: list, name_field: str) -> list[tuple[int | None, int | None]]:
    """Pair rows for the same test, best agreement first. Unpaired truth is missed; unpaired output is invented."""
    pairs = []
    for i, t in enumerate(truth):
        for j, g in enumerate(got):
            a, b = _words(getattr(t, name_field).value), _words(getattr(g, name_field).value)
            overlap = len(a & b) / len(a | b) if a | b else 0.0
            if overlap < 0.5:
                continue
            score = (2 * same("value", t.value.value, g.value.value) + same("date", t.date.value, g.date.value) + overlap)
            pairs.append((-score, abs(i - j), i, j))
    used_t: set[int] = set()
    used_g: set[int] = set()
    matched: list[tuple[int | None, int | None]] = []
    for _, _, i, j in sorted(pairs):
        if i not in used_t and j not in used_g:
            used_t.add(i)
            used_g.add(j)
            matched.append((i, j))
    matched += [(i, None) for i in range(len(truth)) if i not in used_t]
    return matched + [(None, j) for j in range(len(got)) if j not in used_g]


@dataclass
class FieldResult:
    path: str
    truth: str | None
    got: str | None
    correct: bool
    flagged: bool
    issues: list[str] = field(default_factory=list)


@dataclass
class DocumentScore:
    fields: list[FieldResult] = field(default_factory=list)
    rows: int = 0
    rows_exact: int = 0  # name, value, unit and date all right
    rows_missed: int = 0
    rows_invented: int = 0
    details_right: bool = True

    def counts(self) -> dict[str, tuple[int, int]]:
        """Each measure as (part, whole), so documents can be added up and resampled."""
        given = [f for f in self.fields if (f.got or "").strip()]
        trusted = [f for f in given if not f.flagged]
        known = [f for f in self.fields if (f.truth or "").strip()]
        return {
            # Every row there, none invented, and each name, value, unit, date and patient detail right.
            "perfect_reports": (int(self.rows_exact == self.rows and not self.rows_invented and self.details_right), 1),
            "field_accuracy": (sum(f.correct for f in known), len(known)),
            "exact_rows": (self.rows_exact, self.rows),
            "missed_rows": (self.rows_missed, self.rows),
            "invented_rows": (self.rows_invented, self.rows - self.rows_missed + self.rows_invented),
            "silent_error_rate": (sum(not f.correct for f in trusted), len(trusted)),
            "coverage": (len(trusted), len(given)),
        }


def score(truth: ClinicalRecord, got: ClinicalRecord, optional: list = ()) -> DocumentScore:
    """`optional` rows are fair readings nobody has to report, such as a result labelled as the previous one."""
    out = DocumentScore()

    def harmless(row) -> bool:
        return not (row.value.value or "").strip() or any(
            same("test_name", o.test_name.value, row.test_name.value) and same("value", o.value.value, row.value.value)
            and all(not (getattr(row, n).value or "").strip() or same(n, getattr(o, n).value, getattr(row, n).value) for n in ("date", "unit"))
            for o in optional)

    def add(path: str, kind: str, t: FieldValue, g: FieldValue) -> bool:
        ok = same(kind, t.value, g.value)
        if (t.value or "").strip() or (g.value or "").strip():
            flagged, _ = field_routing_flags(g.confidence, bool((g.value or "").strip()))
            out.fields.append(FieldResult(path, t.value, g.value, ok, flagged, g.issues))
        return ok

    for name in DEMOGRAPHICS:
        out.details_right &= add(f"demographics.{name}", name, getattr(truth.demographics, name), getattr(got.demographics, name))
    for section, names in (("vitals", VITAL_FIELDS), ("labs", LAB_FIELDS)):
        rows_t, rows_g = getattr(truth, section), getattr(got, section)
        for i, j in match_rows(rows_t, rows_g, names[0]):
            if i is None and section == "labs" and harmless(rows_g[j]):
                continue
            ok = {}
            for name in names:
                t = getattr(rows_t[i], name) if i is not None else FieldValue()
                g = getattr(rows_g[j], name) if j is not None else FieldValue()
                ok[name] = add(f"{section}[{i if i is not None else '+' + str(j)}].{name}", name, t, g)
            if i is None:
                out.rows_invented += 1
                continue
            out.rows += 1
            out.rows_missed += j is None
            out.rows_exact += j is not None and all(ok[n] for n in names if n != "reference_range")
    return out


def _wilson(part: int, whole: int, z: float = 1.96) -> tuple[float, float]:
    p, d = part / whole, 1 + z * z / whole
    mid = (p + z * z / (2 * whole)) / d
    half = z * math.sqrt(p * (1 - p) / whole + z * z / (4 * whole * whole)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def summarise(documents: list[DocumentScore], *, resamples: int = 2000, seed: int = 7) -> dict[str, dict]:
    """Totals with 95% intervals. Documents are resampled whole, because values in one report aren't independent.

    Resampling can't show uncertainty when every value is right (or wrong), so those use a Wilson interval.
    """
    per_doc = [d.counts() for d in documents]
    rng = random.Random(seed)
    out = {}
    for name in per_doc[0] if per_doc else ():
        cells = [d[name] for d in per_doc]
        part, whole = sum(c[0] for c in cells), sum(c[1] for c in cells)
        if not whole:
            out[name] = {"part": 0, "whole": 0, "rate": None, "low": None, "high": None}
            continue
        if part in (0, whole) or len(cells) < 2:
            low, high = _wilson(part, whole)
        else:
            rates = []
            for _ in range(resamples):
                picked = rng.choices(cells, k=len(cells))
                total = sum(c[1] for c in picked)
                if total:
                    rates.append(sum(c[0] for c in picked) / total)
            rates.sort()
            low, high = rates[int(0.025 * len(rates))], rates[int(0.975 * len(rates)) - 1]
        out[name] = {"part": part, "whole": whole, "rate": round(part / whole, 4),
                     "low": round(low, 4), "high": round(high, 4)}
    return out


def table(summary: dict[str, dict]) -> str:
    lines = []
    for name, s in summary.items():
        shown = "n/a" if s["rate"] is None else (
            f"{100 * s['rate']:5.1f}%  ({s['part']}/{s['whole']})  95% {100 * s['low']:.1f} to {100 * s['high']:.1f}%")
        lines.append(f"  {name.replace('_', ' '):18} {shown}")
    return "\n".join(lines)
