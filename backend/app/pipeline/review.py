"""Decide which results read from a scan may skip review.

Everything else is decided in evidence.py, where any problem sends a value to a reviewer. OCR needs more, because its
mistakes agree with their own quote: 4.7 read as 47 looks right in the text. Tesseract's certainty is not enough on its
own (on validation scan 1008 it was 91% sure of a 44 that was printed 4.4), so a lab row from a scan skips review only when all of these hold:

- the row has a name, a value, a date and a unit we know (x1049/L is not one);
- both readings of the page, prepared differently, have the same words where those are;
- the first reading is sure of them;
- nothing else is on the row, in either reading, except flags and other dates' numbers: it could say "not" or "cancelled";
- the value has as many decimals as its reference range, because a lost point is the commonest mistake,
  and a whole number isn't five or more times the upper limit, which is how a lost point shows when the limits have none.

The patient's details and vital signs on a scan always go to review. scripts/scan_benchmark.py measures the rule.
"""

from __future__ import annotations

import re

from ..coding import units
from ..schemas import FieldValue, Lab
from .extract import _FLAGS as FLAGS
from .extract import ExtractionResult, Token

DECISION_VERSION = "r2"  # r2: also checks size when the range has whole-number limits
MIN_OCR_CONFIDENCE = 80.0  # chosen on validation scans: see docs/PLAN.md, Phase 3

_NUMBER = re.compile(r"\d+(?:\.(\d+))?")
_RANGE = re.compile(r"\(?\s*(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*\)?")


def _decimals(number: str) -> int:
    return len(number.split(".")[1]) if "." in number else 0


def scan_check(result: ExtractionResult, *, min_confidence: float = MIN_OCR_CONFIDENCE, second_read: bool = True, decimals: bool = True):
    """A function for evidence.check_record: lab row -> (issue code or None, what was checked)."""

    def tokens(fv: FieldValue) -> list[Token]:
        return result.tokens_in(*fv.value_span) if fv.value_span else []

    def extra_text(lab: Lab, own: list[Token]) -> bool:
        """Words on the value's line that belong to none of its fields. Other numbers can be other dates' results."""
        text, at = result.full_text, lab.value.value_span[0]
        start, end = text.rfind("\n", 0, at) + 1, text.find("\n", at)
        first = next(a for a, b in result.page_char_offsets.values() if a <= at < b)
        known = {(t.start, t.end) for t in own}
        for t in result.tokens_in(start, end if end >= 0 else len(text)):
            word = text[first + t.start:first + t.end]
            if (t.start, t.end) not in known and word.casefold() not in FLAGS and not _NUMBER.fullmatch(word):
                return True
        return False

    def decide(lab: Lab) -> tuple[str | None, dict]:
        filled = [fv for n in type(lab).model_fields if ((fv := getattr(lab, n)).value or "").strip()]
        found = [tokens(fv) for fv in filled]
        read = [t for ts in found for t in ts if t.conf is not None]
        if not all(found) or not read:
            return "scanned", {}
        lowest = min(t.conf for t in read)
        checks = {"version": DECISION_VERSION, "ocr_confidence": round(lowest), "reads_agree": all(t.agreed for t in read)}
        if second_read and (not checks["reads_agree"] or any(t.missed_beside for ts in [tokens(lab.value)] for t in ts)):
            checks["reads_agree"] = False
            return "scan_reads_differ", checks
        if lowest < min_confidence:
            return "scan_unclear", checks
        needed = (lab.test_name, lab.value, lab.date)
        if not all((fv.value or "").strip() for fv in needed) or not units.parse((lab.unit.value or "").replace("°", "^")):
            return "scan_incomplete", checks
        if extra_text(lab, [t for ts in found for t in ts]):
            return "scan_extra_text", checks
        if decimals:
            number, limits = _NUMBER.fullmatch((lab.value.value or "").strip()), _RANGE.fullmatch((lab.reference_range.value or "").strip())
            if not number or not limits:
                return "scan_no_range", checks
            # 27.0-33.0 and 5-10.5 are both seen: the value has to match the more precise limit.
            checks["decimals_match"] = _decimals(number.group()) == max(map(_decimals, limits.groups()))
            # Limits such as 3-5 show no decimals to compare, but losing a point makes a result at least ten times too big.
            if "." not in number.group() and float(number.group()) >= 5 * float(limits.group(2)):
                checks["decimals_match"] = False
            if not checks["decimals_match"]:
                return "scan_decimals", checks
        return None, checks

    def doubtful(lab: Lab) -> list[str]:
        """The fields of a row under review that may themselves be misread."""
        out = []
        for name in type(lab).model_fields:
            fv = getattr(lab, name)
            value, words = (fv.value or "").strip(), tokens(fv)
            if value and (not words or any(not t.agreed or t.conf is None or t.conf < min_confidence for t in words)
                          or (name == "unit" and not units.parse(value.replace("°", "^")))
                          or (name == "reference_range" and not _RANGE.fullmatch(value))):
                out.append(name)
        return out

    def check(lab: Lab) -> tuple[str | None, dict]:
        problem, checks = decide(lab)
        return problem, {**checks, "doubtful": doubtful(lab)} if problem else checks

    return check
