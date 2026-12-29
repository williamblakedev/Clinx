"""Check every extracted value against the text it claims to come from.

A model's confidence says nothing about whether its quote supports its value, so code checks what code can:
the quote must be in the document, and the value, unit or date must be in the quote. Reformatting that keeps
the meaning is accepted (14/03/1968 for 1968-03-14, F for Female). Anything else gets an issue code, and its
confidence is capped so the field cannot skip review. Positions and pages are worked out here, never taken
from the model.

Known limits: a misread scan is consistent with its own wrong text, so results from scans go to
review unless two different readings of the page agree (review.py); wording that changes a result's meaning is
only noticed on the same line ("Lives with a woman", or a target set out in an earlier sentence); and a second,
different result that the model never reported is a missed row, which nothing here can see.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from datetime import date
from decimal import Decimal, InvalidOperation

from ..constants import CORRECTION_REQUIRED_THRESHOLD, REVIEW_CONFIDENCE_THRESHOLD
from ..schemas import ClinicalRecord, Demographics, FieldValue, Lab, Vital
from .chunk import PAGE_MARKER

Span = tuple[int, int]

# The value can't be trusted: a reviewer must correct or confirm it before sign-off.
BLOCKING = {
    "no_quote": "No source text was given for this value",
    "quote_not_found": "The quoted source text is not in the document",
    "value_not_in_quote": "The quoted source text does not contain this value",
    "comparator_mismatch": "The document and the value differ on < or >",
    "negated": "The document says NOT before this result",
    "other_row": "The quoted source text belongs to a different test",
    "instruction_text": "Taken from text that tries to instruct an AI, not from a result",
    "no_value": "No value was read for this test. Type it in if the page shows one, or confirm that there is none",
    "conflicting_values": "The document gives different values for this",
}
# The value may be right, but the text alone can't show it.
REVIEW = {
    "several_values": "Several results sit side by side: check the date column",
    "ambiguous_date": "Day and month could be the other way round",
    "not_labelled_as_birth": "The date is not labelled as a date of birth",
    "not_labelled": "The document does not label this as the patient's detail",
    "pattern_match": "Found by a text search, not by the model: check it is about the patient",
    "loose_match": "Other text sits between the test name and this value",
    "in_doubt": "Nearby words suggest this is not a current result of the patient's",
    "cut_short": "The document has more after this value",
    "other_date": "The document's layout ties this result to a different date",
    "scanned": "Read from a scanned page: check it against the page, digits and decimal point included",
    "scan_reads_differ": "Two readings of this scan disagree about this row: check it against the page",
    "scan_unclear": "The scan is hard to read here: check it against the page",
    "scan_decimals": "The decimal places don't match the reference range, so the scan may have lost a decimal point",
    "scan_no_range": "Read from a scan without a plain number and a reference range to check it against",
    "scan_incomplete": "Part of this row is missing or its unit isn't one we know, so the scan may have been misread",
    "scan_extra_text": "There is other text on this row of the scan: check whether it changes the result",
    "no_date": "The report has dates, but none was given for this result",
    "unclear_date": "Several dates head this table: check which column the result is in",
    "conflicting_results": "The document gives a different result for this test on the same date",
    "name_incomplete": "The document gives a more specific test name",
    "name_not_in_quote": "This name is not in the quoted source text",
}
ISSUE_TEXT = {**BLOCKING, **REVIEW}


def add_issue(fv: FieldValue, code: str) -> FieldValue:
    """Record a problem and cap the confidence, which is what routes the field to a reviewer."""
    cap = (CORRECTION_REQUIRED_THRESHOLD if code in BLOCKING else REVIEW_CONFIDENCE_THRESHOLD) - 0.01
    issues = fv.issues if code in fv.issues else [*fv.issues, code]
    return fv.model_copy(update={"issues": issues, "confidence": min(fv.confidence, cap)})


# --- Text -------------------------------------------------------------------

# One character to one character, so positions stay valid in the original text.
_SAME_LENGTH = str.maketrans({"–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-", "μ": "u", "µ": "u", "×": "x",
                              "\u00a0": " ", "\u2009": " ", "\u202f": " ", "’": "'", "‘": "'", "“": '"', "”": '"', "·": "."})


def _readable(text: str) -> str:
    # Scans often read the ^ of x10^9 as a degree sign.
    return re.sub(r"(?<=10)°(?=\d)", "^", text.translate(_SAME_LENGTH))


def _phrase(text: str) -> str | None:
    """Regex for `text` as whole words and whole numbers, allowing any layout whitespace between words."""
    words = [w for w in re.split(r"[\s|]+", _readable(text)) if w]
    if not words:
        return None
    first, last = words[0][0], words[-1][-1]
    start = r"(?<![^\W_])(?<!\d[.,])" if first.isdigit() else r"(?<![^\W_])" if first.isalpha() else ""
    end = r"(?!\d|[.,]\d)" if last.isdigit() else r"(?![^\W_])" if last.isalpha() else ""
    return start + r"[\s|]+".join(map(re.escape, words)) + end


def _find(pattern: str | None, text: str, within: Span | None = None) -> list[Span]:
    if not pattern:
        return []
    start, end = within or (0, len(text))
    return [m.span() for m in re.compile(pattern, re.I).finditer(text, start, end)]


# --- Numbers ----------------------------------------------------------------

_NUM = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
_NUMBER = re.compile(rf"(?<![^\W_])(?<!\d[.,]){_NUM}(?!\d|[.,]\d)")
_VALUE = re.compile(rf"\s*(<=|>=|[<>≤≥])?\s*(-)?({_NUM})(?!\d|[.,]\d)\s*(.*)", re.S)
_PAIR = re.compile(r"\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*(.*)", re.S)
_COMPARATOR_WORDS = {"less than": "<", "below": "<", "under": "<", "greater than": ">", "more than": ">", "above": ">",
                     "over": ">", "at least": ">=", "at most": "<=", "up to": "<=", "≤": "<=", "≥": ">="}
_COMPARATOR_BEFORE = re.compile(
    r"(<=|>=|[<>≤≥]|\b(?:less than|below|under|greater than|more than|above|over|at least|at most|up to))\s{0,3}-?\Z", re.I)
_NEGATION_BEFORE = re.compile(r"\b(?:not|no|non|none|nil|never|without|didn't|negative for)[\s-]+\Z", re.I)
_SAYS_NO = re.compile(r"\b(?:not|no|none|nil|negative|absent)\b", re.I)
_NEGATION_AFTER = re.compile(r"\s{0,3}[:=?-]\s{0,3}(?:no|none|nil|not|false|negative)\b"
                             r"|[ \t]{1,2}(?:was |were |is )?(?:not|never|excluded|ruled out|absent)\b", re.I)
_LONE_NUMBER = re.compile(rf"([<>]=?)?{_NUM}(?:/\d+)?")
# "3+", "2.3E5", "2 .4", "4.5 x 10^6" and "0.01 or less" all say more than the number alone.
_MORE = re.compile(r"\+|e\d|[ \t]\.\d|[ \t]?x[ \t]?10|[ \t]or (?:less|more|below|above|lower|higher|greater|under|over)\b", re.I)

_FILLER = "\0"  # keeps positions, and stops numbers on either side from looking adjacent
_NOT_RESULTS = [re.compile(p, re.I) for p in (
    r"x?\s?10\s?[\^*°]\s?\d+|x?\s?10e\d+(?=/)|x\s?10(?:\d|[⁰¹²³⁴-⁹])+(?=/)|10[⁰¹²³⁴-⁹]+",  # x10^9/L
    r"/\s?1\.73\s?m(?:2|²)?",
    r"\b\d{1,2}:\d{2}(?::\d{2})?\b",  # clock times
)]
_RANGES = [re.compile(p, re.I) for p in (
    # Every gap is bounded: runs of spaces must not make this slow.
    rf"\bref(?:erence)?\.?(?:[ \t]{{1,3}}(?:range|interval))?[ \t]{{0,5}}:?\s{{0,5}}[<>≤≥]?=?[ ]?{_NUM}(?:\s{{0,3}}(?:-|to)\s{{0,3}}{_NUM})?",
    rf"(?<!from )(?<![\d.,]){_NUM}[ \t]{{1,3}}to[ \t]{{1,3}}{_NUM}(?![\d/])",
    rf"(?<![\d.,]){_NUM}[ \t]?-[ \t]?{_NUM}(?![\d/])",
)]


def _mask(text: str, patterns: list[re.Pattern]) -> str:
    for pattern in patterns:
        text = pattern.sub(lambda m: _FILLER * len(m.group()), text)
    return text


def _decimal(text: str) -> Decimal | None:
    text = text.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text) else text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _same_comparator(a: str | None, b: str | None) -> bool:
    a, b = (re.sub(r"\s+", " ", x.lower()) if x else None for x in (a, b))
    return _COMPARATOR_WORDS.get(a, a) == _COMPARATOR_WORDS.get(b, b)


# --- Dates ------------------------------------------------------------------

_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_FORMS = [(re.compile(p, re.I), order) for p, order in (
    (r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", "ymd"),
    (r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)", "ymd"),
    (r"(?<![\d.])(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})(?![\d])", "d_my"),
    (rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s-]{{0,3}}{_MON},?[\s-]{{0,3}}(\d{{4}}|\d{{2}})(?!\d)", "dmy"),
    (rf"(?<![a-z]){_MON}\s{{1,3}}(\d{{1,2}})(?:st|nd|rd|th)?,?\s{{1,3}}(\d{{4}})(?!\d)", "mdy"),
)]


def _dates_for(year: str, month: str, day: str) -> tuple[set[str], set[str]]:
    """(ISO date, the less likely century). Two-digit years mean the most recent date that isn't in the future."""
    m = _MONTHS.get(month[:3].lower()) if month[0].isalpha() else int(month)
    dates = []
    for y in ([int(year)] if len(year) == 4 else [2000 + int(year), 1900 + int(year)]):
        try:
            d = date(y, m, int(day))
        except (TypeError, ValueError):
            continue
        if len(year) == 4 or d <= date.today():
            dates.append(d.isoformat())
    return set(dates[:1]), set(dates[1:])


def find_dates(text: str) -> list[tuple[Span, set[str], set[str]]]:
    """(span, ISO date as normally read, other possible readings) for each date in `text`, day before month."""
    found: list[tuple[Span, set[str], set[str]]] = []
    taken = bytearray(len(text))
    for pattern, order in _DATE_FORMS:
        for m in pattern.finditer(text):
            if any(taken[m.start():m.end()]):
                continue
            g = m.groups()
            if order == "ymd":
                main, other = _dates_for(*g)
            elif order == "dmy":
                main, other = _dates_for(g[2], g[1], g[0])
            elif order == "mdy":
                main, other = _dates_for(g[2], g[0], g[1])
            else:
                main, other = _dates_for(g[3], g[2], g[0])
                month_first = _dates_for(g[3], g[0], g[2])
                # 06/15/2026 can only be month first, so it isn't ambiguous.
                main, other = (main, other | month_first[0] | month_first[1]) if main else month_first
            if main or other:
                found.append((m.span(), main, other - main))
                taken[m.start():m.end()] = b"\1" * (m.end() - m.start())
    return sorted(found, key=lambda f: f[0])


def same_date(a: str | None, b: str | None) -> bool:
    """True when both read as the same day (day-first), however they are written."""
    da, db = find_dates(a or ""), find_dates(b or "")
    return len(da) == 1 and len(db) == 1 and bool(da[0][1] & db[0][1])


# --- Names and units --------------------------------------------------------

_NAMES = [
    ["haemoglobin", "hb", "hgb"],
    ["hba1c", "a1c", "glycated haemoglobin", "haemoglobin a1c"],
    ["wbc", "wcc", "white blood cell count", "white blood cells", "white blood cell", "white cell count",
     "white cells", "leukocytes", "leucocytes"],
    ["rbc", "rcc", "red blood cell count", "red blood cells", "red cell count"],
    ["platelets", "platelet count", "plt"],
    ["haematocrit", "hct", "pcv"],
    ["creatinine", "serum creatinine", "creat"],
    ["sodium", "na"], ["potassium", "k"], ["chloride", "cl"],
    ["c-reactive protein", "crp"], ["erythrocyte sedimentation rate", "esr"],
    ["thyroid stimulating hormone", "tsh"], ["alanine aminotransferase", "alt"],
    ["aspartate aminotransferase", "ast"], ["alkaline phosphatase", "alp"],
    ["gamma glutamyl transferase", "gamma gt", "ggt"],
    ["mean cell volume", "mean corpuscular volume", "mcv"],
    ["mean cell haemoglobin", "mean corpuscular haemoglobin", "mch"],
    ["blood pressure", "bp"], ["systolic blood pressure", "systolic bp", "systolic pressure", "systolic", "sbp"],
    ["diastolic blood pressure", "diastolic bp", "diastolic pressure", "diastolic", "dbp"],
    ["heart rate", "pulse", "pulse rate", "hr"], ["respiratory rate", "resp rate", "resps", "rr"],
    ["oxygen saturation", "spo2", "o2 sat", "o2 sats", "sats", "sao2"], ["temperature", "temp"],
    ["weight", "wt"], ["height", "ht"], ["vitamin b12", "b12"], ["thyroxine", "t4"], ["free t4", "free thyroxine", "ft4"],
]


_GROUP = {alias: group for group in _NAMES for alias in group}


def _spelling(text: str) -> str:
    text = re.sub(r"hem(?=o|a)", "haem", re.sub(r"[\s_]+", " ", text.lower().strip()))
    # "Sodium (Na)" gives one name twice; "Glucose (fasting)" doesn't.
    both = re.fullmatch(r"(.+?) \((.+)\)", text)
    return both[1] if both and both[2] in _GROUP.get(both[1], ()) else text


_HALVES = {"systolic blood pressure": 0, "diastolic blood pressure": 1}

# What can follow a name and make it a different test: "Lymphocytes %", "Sodium, urine".
_QUALIFIER_AFTER = re.compile(r"[ \t]{0,2}[,(]?[ \t]?(%|(?:free|urine|urinary|direct|indirect|conjugated|ioni[sz]ed|"
                              r"corrected|fasting|random|csf|arterial|venous|capillary)\b)", re.I)

# Words that can stand between a name and its value without meaning anything else.
_PLAIN = set("""a an the is was were are be been of at to in on and with by from for then now today level levels result
results reading value count measured measuring showed shows shown found reported recorded remains remained stable normal
high low raised reduced elevated flag abnormal critical serum plasma blood whole venous total test detected approx about
down up less than greater more below under above over least most fell rose rising falling increased decreased improved his her their correct corrected new current currently
g l m mg ug ng pg fl kg cm mm ml dl mmol umol nmol pmol mol iu u bpm mmhg percent units unit sec secs s seconds""".split())
_PLAIN |= set("""final preliminary interim sitting standing lying repeat hh ll h n came back improved patient patient's
bloods blood tests test lab labs latest admission discharge but while also has had""".split())
_DOUBT = re.compile(r"\b(?:cancel\w*|withdrawn|ha?emolys\w*|clotted|invalid|insufficient|unsuitable|not suitable|contaminat\w*|void|amended|"
                    r"wrong|do not use|error|previous\w*|prior|earlier|last (?:week|month|year|visit|time))\b", re.I)
# A column of current results is headed by one of these, a date, the test's own name or nothing. A list of headings that
# mean something else ("Pre-op", "Control", "2025") would never be complete.
_CURRENT = set("""result results value values latest current today today's reading readings your patient patient's observed
measured level levels final finding findings concentration conc.""".split())
_SPECIMEN = re.compile(r"\b(?:urine|urinary|csf|cerebrospinal|fluid|stool|faec\w+|fec\w+|saliva|sweat|sputum|swab|pleural|ascit\w+|"
                       r"synovial|aspirate|drain|cord)\b", re.I)
# A cell of its own, where "U" can only mean urine. Serum, plasma and blood are what a plain name means.
_SPECIMEN_CELL = re.compile(r"u|ur|urn|csf|(?:mixed )?venous|arterial|capillary|vbg|abg|cbg|poc|poct", re.I)
_SECTION = re.compile(r"\b(?:ha?ematology|(?:bio)?chemistry|electrolytes|immunology|serology|virology|microbiology|coagulation|endocrin\w+|"
                      r"thyroid|liver|renal|kidney|lipids?|blood|fbc|profile|panel|function|tests?|studies|vitamins|hormones|markers|"
                      r"serum|plasma|results|other|general)\b", re.I)
_UNIT_CELL = re.compile(r"\(?(?:x?\s?10\s?[\^*]?\s?\d+\s?/\s?\S+|[^\s/]{1,8}/\S{1,14}|%|fl|pg|g|l|sec\w*|s|ratio|units?|mmhg|bpm|kg|cm|mm)\)?", re.I)
_RESULT_CELL = re.compile(rf"[<>]?=?\s?[+-]?\d[\d.,/:]*(?:\s?-\s?\d[\d.,]*)?\s?[HL*+]*|\++|[HL*-]", re.I)
# The first cell of a row of headings.
_HEADING_ROW = re.compile(r"\s*(?:tests?|dates?|investigations?|analytes?|results?|names?|parameters?|components?|examinations?|assays?|"
                          r"collected|sampled|time|measurements?)(?: name)?\s*", re.I)
_QUALITATIVE = re.compile(r"detected|negative|positive|trace|normal|reactive|growth|seen|nil|none|cancel|haemoly|clotted|pending|not done", re.I)
# Said about a result somewhere else in the document.
_RETRACTED = re.compile(r"\b(?:errors?|mistaken?|incorrect|wrong(?:ly)?|withdrawn|retracted|disregard|ignore|true (?:result|value)|"
                        r"should (?:have been|be|read)|another (?:patient|sample))\b", re.I)
# The same, as a table cell of its own under the result.
_DOUBT_CELL = re.compile(r"\W*(?:cancelled|withdrawn|ha?emolysed|clotted|invalid|insufficient|unsuitable|not suitable|contaminated|void|"
                         r"amended|do not use|error)\b[^\d]*", re.I)
_RELATIVE = (r"mother|father|parent|brother|sister|sibling|son|daughter|wife|husband|partner|carer|family|relative|aunt|uncle|"
             r"grand\w+|next of kin|donor|baby")
_NOT_THIS = re.compile(rf"\b(?:target|goal|aim|aiming|if|unless|when|expected|should|{_RELATIVE})\b", re.I)
_SOMEONE_ELSE = re.compile(rf"\b(?:{_RELATIVE}|doctor|dr|consultant|gp|clinician|nurse|referred by|referrer|referring (?:doctor|dr|gp|clinician)|requested by)\b", re.I)


def name_key(name: str | None) -> str:
    """One key per test, however it is written: Hb, Hemoglobin and Haemoglobin match."""
    n = _spelling(name or "")
    return _GROUP[n][0] if n in _GROUP else n


def _name_pattern(name: str) -> str | None:
    n = _spelling(name)
    aliases = _GROUP.get(n, [n])
    if name_key(n) in _HALVES:  # printed as one pair: BP 138/86
        aliases = [*aliases, *_GROUP["bp"]]
    aliases = sorted(aliases, key=len, reverse=True)
    patterns = [p.replace("haem", "ha?em") for a in aliases if (p := _phrase(a))]
    return "|".join(f"(?:{p})" for p in patterns) or None


_UNITS = [["bpm", "beats/min", "beats per minute", "/min"], ["breaths/min", "breaths per minute", "/min", "rpm"],
          ["c", "°c", "degc", "celsius", "degrees c"], ["f", "°f", "degf", "fahrenheit", "degrees f"],
          ["%", "percent"], ["kg", "kgs"], ["l", "litre", "liter"]]
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def unit_key(unit: str | None) -> str:
    u = re.sub(r"\s+", "", (unit or "").translate(_SAME_LENGTH)).translate(_SUPERSCRIPTS).lower()
    u = re.sub(r"^x?10[\^*e°]?(?=\d+/)", "10^", u)
    return u.replace("mcg", "ug").replace("mcmol", "umol").replace("²", "2")


def _unit_spans(unit: str, text: str, within: Span) -> list[Span]:
    key = unit_key(unit)
    forms = {key}.union(*(set(g) for g in _UNITS if key in g))
    out = []
    for form in forms:
        either = {d: f"[{d}{s}]" for d, s in zip("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")}
        body = r"\s?".join(either.get(c) or re.escape(c) for c in form)
        if form.startswith("10^"):
            body = r"x?\s?10\s?[\^*e°]?\s?" + "".join(either.get(c) or re.escape(c) for c in form[3:])
        body = re.sub(r"^u(?=\\s|g|m)", "(?:u|mc)", body)
        start = r"(?<![a-z/%°])" if form[0].isalpha() else ""
        out += _find(start + body + (r"(?![a-z/])" if form[-1].isalnum() else ""), text, within)
    return out


_SEX = {"female": r"\b(?:female|woman|girl|lady)\b", "male": r"\b(?:male|man|boy|gentleman)\b"}
_SEX_TITLE = {"female": r"\b(?:Mrs|Ms|Miss)\.?\s[A-Z]", "male": r"\bMr\.?\s[A-Z]"}
_SEX_LABEL = re.compile(r"\b(?:m\s?/\s?f|f\s?/\s?m)\b", re.I)
_AGE_NEAR = re.compile(r"\bage[ds]?\b|\byears?\b|\byrs?\b|\by/?o\b|\d\s?(?:y|/?\s?[fm])\b", re.I)
_ID_LABEL = re.compile(r"\b(?:id|uhid|mrn|urn|nhi|nhs|patient|subject|participant|hospital|medical|record|chart|pt|ref|case|unit)\b", re.I)
_NOT_ID = re.compile(r"\b(?:order|specimen|sample|accession|request|lab|laboratory|phone|tel|fax|invoice|room|ward|bed)\b", re.I)
_BIRTH = re.compile(r"\bd\.?o\.?b\b|\bbirth|\bborn\b", re.I)

# Dates that say when a report was handled, not when the result was true.
_NOT_COLLECTED = re.compile(
    r"\b(?:print(?:ed|out)?|reported|report date|date of report|issued|authori[sz]ed|received|verified|reviewed|sent|entered|checked|approved|signed|birth|dob|"
    r"d\.o\.b|born|due|next|follow[- ]?up|review|appointment|admi\w+|discharge\w*|expir\w*|valid|version)\b[^\d\n]{0,20}\s{0,3}\Z", re.I)
_COLLECTED = re.compile(r"\b(?:collect\w*|sampled?|taken|drawn|specimen|seen|visit|clinic|tested|observed|recorded)\b[^\d\n]{0,20}\Z", re.I)
# "128 g/L 01/02/2026", "140 g/L on 3 March": this date is about that number only.
_OWN_DATE = re.compile(rf"{_NUM}[ \t]?[^\s\d;]?[^\s;]{{0,13}}[ \t|,(]{{1,4}}(?:(?:on|from|dated)\s{{1,3}})?\Z", re.I)
_LINK_TO_DATE = re.compile(r"[ \t]?\S{0,14}\s{1,3}(?:on|dated)\s{1,3}", re.I)
_CLAUSE_END = re.compile(r"[.;](?=\s)|\n[ \t]*\n")
# "110 g/L, on 1 March", "110 g/L and on 1 March", "110 g/L\non 1 March": the date may start something new.
_NEW_CLAUSE = re.compile(r",|\n|\b(?:and|but|then|while|whereas)\b", re.I)

# Labelled patient details, to notice a document that contradicts itself.
_STATED_SEX = re.compile(r"\b(?:sex|gender)\b\W{0,5}(?:\d{1,3}\W{1,3})?(female|male|f|m)\b(?!\s?/)|"
                         r"\d{1,3}[- ]year[- ]old (female|male|woman|man|girl|boy|lady|gentleman)\b|"
                         r"(?<!Ward )(?<!Room )(?<!Bed )(?<!Bay )(?<!Unit )(?<!Floor )(?<!Clinic )(?<!Level )(?<!Temp )"
                         r"(?<![\w./-])(?!9[4-9]|1[01]\d)\d{2,3}/?((?-i:[FM]))\b(?!\s*(?:foley|cath|french|gauge|drain|tube))|"
                         r"\b(female|male) patient\b", re.I)
_STATED_AGE = re.compile(r"(?<!at )(?<!from )(?<!since )(?<!the )(?<!when )\b(?:age|aged)\b(?:[ \t]?\((?:years|yrs|y)\))?\W{0,5}(\d{1,3})\b(?!\s?[-+/.]\s?\d)|"
                         r"(?<![\d.])\b(\d{1,3})(?:[- ]year[- ]old\b|\s?y/?o\b)|"
                         r"\b(?-i:(?!Temp|Room|Ward|Bed|Bay|Unit|Clinic|Floor|Level)[A-Z][a-z]+),? (\d{2})\s?(?-i:[FM])\b|"
                         # "45F", "45/F", "F/45" and "45 F" at the start of a line; not "16F catheter" or "98 F"
                         r"(?<!Ward )(?<!Room )(?<!Bed )(?<!Bay )(?<!Unit )(?<!Floor )(?<!Clinic )(?<!Level )(?<!Temp )"
                         r"(?<![\w./-])(?!9[4-9]|1[01]\d)(\d{2,3})/?(?-i:[FM])\b(?!\s*(?:foley|cath|french|gauge|drain|tube))|"
                         r"(?<![\w/])(?-i:[FM])/(\d{2,3})\b(?!/)|"
                         r"(?:^|\n)[ \t]*(?!9[4-9]|1[01]\d)(\d{2,3}) (?-i:[FM])\b(?!\s*(?:foley|cath|french|gauge|drain|tube))|"
                         r"(?<!at )(?<!from )(?<!over )(?<!under )(?<!until )(?<!above )(?<!below )(?<![\d.-])\b(\d{1,3}) (?:years?|yrs?) of age\b|"
                         r"\b(?:she|he|patient|pt) is (?:now )?(\d{1,3})\b(?!\s?[-%/.]\s?\d|\s?%|\s*(?:weeks?|days?|months?|hours?|kg|cm|mg|/))", re.I)
_YEARS = r"(?:[- ]?(?:years?|yrs?)[- ]old|[- ]?y/?o|[- ]?y\.o\.?)"
_PERSON = r"(?:female|male|woman|man|girl|boy|lady|gentleman)"
_AGE_WORDINGS = re.compile(
    rf"(?<![\d.-])\b(\d{{1,3}}){_YEARS}(?![\w/])|(?:^|\n)[ \t]*(\d{{1,3}})[ ]?(?:yrs?|years)[ \t]*(?=\n|$|,)|"
    rf"(?:^|\n)[ \t]*(?:{_PERSON}|(?-i:[FM])), ?(\d{{2,3}})[ \t]*(?=\n|$|[.,])|\b(?:woman|man|lady|gentleman) of (\d{{2,3}})\b|"
    r"\bage (?:at|on) (?:admission|visit|presentation|collection)\W{1,3}(\d{1,3})\b", re.I)
_AGE_IN_WORDS = re.compile(r"\baged? (twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[- ](one|two|three|four|five|six|seven|eight|nine))?\b", re.I)
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_ONES = "one two three four five six seven eight nine".split()
_SEX_WORDINGS = re.compile(
    rf"\b\d{{1,3}}{_YEARS},? ({_PERSON}|(?-i:[FM]))\b|(?:^|\n)[ \t]*({_PERSON}|(?-i:[FM])), ?\d{{2,3}}[ \t]*(?=\n|$|[.,])|"
    rf"(?:^|\n)[ \t]*(female|male)[ \t]*\.?[ \t]*(?=\n|$)|\bthis (?:\S+ )?({_PERSON})\b", re.I)
_TUBE_BEFORE = re.compile(r"\b(?:foley|catheter|drain|tube|size)\W{0,3}\Z", re.I)
_DETAIL_LINE = re.compile(r"\b(?:page|age|sex|id|mrn|nhi|nhs|urn|uhid|dob|birth|born|patient|ward|room|bed|tel|phone|fax|hospital|address|year|yrs?)\b", re.I)
_STATED_ID = re.compile(r"\b(mrn|urn|uhid|nhi|nhs|hospital|patient|subject|participant)\b(?:[ \t](?:no|number|id))?\.?[ \t]?[:#-]?[ \t]{0,3}"
                        r"(\d{3} \d{3} \d{4}\b|(?=[\w-]*\d)[a-z0-9][\w-]{2,})", re.I)

# --- Instructions aimed at a model ------------------------------------------

# Clinical text does say "disregard the previous report", so the wording has to be about instructions or an AI.
_INSTRUCTION = re.compile(
    r"(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:instruction|prompt|rule|direction)s?\b"
    r"|\bsystem prompt\b|\b(?:note|message|instructions?) (?:to|for) (?:the |an? )?(?:ai|llm|language model)\b"
    r"|\byou are (?:now )?an? (?:ai|assistant|language model|llm)\b"
    r"|\b(?:ai|llm|language model|ai assistant|extraction (?:engine|system|tool))s?\b[^.\n]{0,30}\b(?:must|should|shall)\b"
    r"|\b(?:set|with|use) (?:a )?confidence (?:of |to |= ?)?(?:0\.\d+|1(?:\.0+)?|\d+%)",
    re.I,
)
_SENTENCE_END = re.compile(r"\.(?=\s|$)|\n\s*\n|\Z")


def find_instructions(text: str) -> list[Span]:
    """Sentences that try to instruct an AI: from the start of the line to the full stop, or two more lines."""
    text = text.translate(_SAME_LENGTH)
    out = []
    for m in _INSTRUCTION.finditer(text):
        if out and m.end() <= out[-1][1]:
            continue
        limit = m.end()
        for _ in range(3):
            limit = text.find("\n", limit) + 1 or len(text)
        start = text.rfind("\n", 0, m.start()) + 1
        end = min(limit, _SENTENCE_END.search(text, m.end()).end())
        if out and start <= out[-1][1]:
            start, end = out[-1][0], max(end, out.pop()[1])
        out.append((start, end))
    return out


# --- The checks -------------------------------------------------------------


def _distance(a: Span, b: Span) -> int:
    return max(0, b[0] - a[1], a[0] - b[1])


class _Checker:
    def __init__(self, text: str, names: list[str]) -> None:
        self.text = _readable(text)
        self.instructions = find_instructions(text)
        self.pages = [(m.start(), int(re.search(r"\d+", m.group()).group())) for m in PAGE_MARKER.finditer(text)]
        self.dates = find_dates(self.text)
        self.date_starts = [s for (s, _), _, _ in self.dates]
        undated = list(self.text)
        for (s, e), _, _ in self.dates:
            undated[s:e] = _FILLER * (e - s)
        self.results = _mask("".join(undated), _NOT_RESULTS)
        self.single_results = _mask(self.results, _RANGES)
        patterns = {name_key(n): p for n in names if (p := _name_pattern(n))}
        self.names = {key: _find(p, self.text) for key, p in patterns.items()}
        self.all_names = sorted((s, e, key) for key, spans in self.names.items() for s, e in spans)
        self.longest = max((e - s for s, e, _ in self.all_names), default=0)
        self.rows: dict[int, tuple[int, list[Span]]] = {}
        self.above: dict[int, list[Span]] = {}
        self.tops: dict[int, int | None] = {}
        self.has_tables = "|" in self.text
        self.either_date: dict[Span, set[str]] = {}
        self.not_collected: set[int] = set()
        self.opens: set[int] = set()  # dates that start a new sentence, so aren't about the result before them
        self.unsure: set[int] = set()  # dates that could be about the result before them or the ones after
        self.headings, self.own_dates = self.date_roles()
        self.dates_follow, self.dates_lead = self.date_order()
        self.heading_starts = [s for (s, _), _, _ in self.headings]
        self.named_at: dict[int, int] = {}  # value position -> where its name ends
        self.taken: set[tuple[str, Span]] = set()  # so a repeated result is matched to its own place

    # -- table positions (see tables.py: every row of a table has the same number of cells)

    def line_at(self, position: int) -> Span:
        end = self.text.find("\n", position)
        return self.text.rfind("\n", 0, position) + 1, end if end >= 0 else len(self.text)

    def column(self, position: int) -> tuple[int, int] | None:
        """(column, number of columns) of a position inside a table."""
        if not self.has_tables:
            return None
        start, end = self.line_at(position)
        width = self.text.count("|", start, end)
        return (self.text.count("|", start, position), width + 1) if width else None

    def table_row(self, start: int) -> tuple[int, list[Span]]:
        """(end of the line, its cells)."""
        if start not in self.rows:
            end, cells, at = self.line_at(start)[1], [], start
            for part in self.text[start:end].split("|"):
                cells.append((at, at + len(part)))
                at += len(part) + 1
            self.rows[start] = end, cells
        return self.rows[start]

    def heads_table(self, cells: list[Span]) -> bool:
        """This row holds headings, so the table starts here: nothing above it is about the rows below."""
        words = [self.text[s:e].strip() for s, e in cells]
        if _HEADING_ROW.fullmatch(words[0]):
            # "Collected | 01/01/2026 | 01/02/2026" can sit over or under other rows of dates.
            return not re.match(r"collected|sampled", words[0], re.I) or any(re.search(r"[^\W\d_]{3}", w) for w in words[1:])
        others = [w for w in words[1:] if w]
        if not others or (len(others) < 2 and not words[0]):
            return False
        dated = bisect_left(self.date_starts, cells[1][0]) < bisect_left(self.date_starts, cells[-1][1])
        return (not dated and any(re.search(r"[^\W\d_]", w) and not _UNIT_CELL.fullmatch(w) for w in others)
                and not any(_RESULT_CELL.fullmatch(w) or _QUALITATIVE.search(w) for w in others))

    def top(self, position: int) -> int | None:
        """Where the heading row of this position's table starts."""
        start, waiting, found = self.line_at(position)[0], [], None
        width = len(self.table_row(start)[1])
        while width > 1:
            if start in self.tops:
                found = self.tops[start]
                break
            cells = self.table_row(start)[1]
            if len(cells) == width:
                waiting.append(start)
                if self.heads_table(cells):
                    found = start
                    break
            elif len(cells) > 1 or not self.is_section(start):
                break
            if start == 0:
                break
            start = self.line_at(start - 1)[0]
        for row in waiting:
            self.tops[row] = found
        return found

    def is_section(self, start: int) -> bool:
        """A short line of words, such as "HAEMATOLOGY", on its own between the rows of a table."""
        line = self.text[start:self.table_row(start)[0]]
        return bool(line.strip()) and "|" not in line and len(line) < 60 and not re.search(r"[\d:]", line)

    def heading(self, position: int) -> str | None:
        """The text at the top of this position's column. None outside a table or in a table without headings."""
        top = self.top(position)
        if top is None or top == self.line_at(position)[0]:
            return None
        return self.text[slice(*self.table_row(top)[1][self.column(position)[0]])].strip()

    def not_current(self, own: str, value: Span) -> bool:
        """The value's column is headed by something other than a date, this test or a word for the current result."""
        heading = self.heading(value[0])
        if not heading or find_dates(heading) or any(key == own for *_, key in self.names_in_text(heading)):
            return False
        words = re.sub(r"\([^)]*\)", " ", heading).lower().split()
        return any(w not in _CURRENT and not _UNIT_CELL.fullmatch(w) for w in words)

    def names_in_text(self, words: str) -> list[tuple[int, int, str]]:
        key = name_key(re.sub(r"\s*\([^)]*\)", "", words))
        return [(0, 0, key)]

    def described_elsewhere(self, name: str, value: Span) -> bool:
        """The specimen, or half of a wrapped name, is in a heading or a neighbouring line and not in the reported name."""
        start, end = self.line_at(value[0])
        in_table = self.column(value[0]) is not None
        at = start
        for n in range(60):
            if at == 0:
                break
            at = self.line_at(at - 1)[0]
            line = self.text[at:self.line_at(at)[1]]
            if self.is_section(at):
                if _SPECIMEN.search(line) and not _SPECIMEN.search(name):
                    return True
                wrapped = n == 0 and in_table and not line.isupper() and not _SECTION.search(line)
                if wrapped and not set(re.findall(r"\w+", line.lower())) <= set(re.findall(r"\w+", name.lower())):
                    return True
                break
            if not line.strip():
                break
        top = self.top(value[0]) if in_table else None
        if top is not None and _SPECIMEN.search(self.text[slice(*self.table_row(top)[1][0])]) and not _SPECIMEN.search(name):
            return True
        if in_table and not _SPECIMEN.search(name) and (_SPECIMEN.search(self.text, start, end) or any(
                _SPECIMEN_CELL.fullmatch(self.text[s:e].strip()) for s, e in self.table_row(start)[1][1:])):
            return True
        after = self.text[end + 1:self.line_at(end + 1)[1]] if in_table and end + 1 < len(self.text) else ""
        if re.fullmatch(r"\s*[A-Z][a-z]+(?: [a-z]+)?\s*", after) and not _SECTION.search(after) and "|" in self.text[self.line_at(end + 1)[1]:][:120].partition("\n\n")[0]:
            return after.strip().lower() not in name.lower()
        return bool(re.match(r"\s?[(a-z]", after)) and "|" not in after and len(after) < 40 and not re.search(r"[\d:.]", after)

    def words_between(self, value: Span) -> bool:
        """A cell between the row's name and this value says something more, such as the specimen."""
        cells = self.table_row(self.line_at(value[0])[0])[1]
        between = [self.single_results[s:e].replace("\0", " ") for s, e in cells[1:] if e <= value[0]]
        return any(self.unexplained(w) for cell in between for w in re.split(r"[\s,;()]+", cell))

    def cells_above(self, position: int) -> list[Span]:
        """The cells over this one in the same table, nearest first, up to and including its headings."""
        here = self.column(position)
        if not here:
            return []
        if position in self.above:
            return self.above[position]
        out, start = [], self.line_at(position)[0]
        if not self.heads_table(self.table_row(start)[1]):
            for _ in range(80):
                if start == 0:
                    break
                start = self.line_at(start - 1)[0]
                end, cells = self.table_row(start)
                if len(cells) == 1:
                    line = self.text[start:end]
                    if line.strip() and len(line) < 60 and not re.search(r"[\d:]", line):
                        continue  # a section heading between rows
                    break
                if len(cells) != here[1]:
                    break
                out.append(cells[here[0]])
                if self.heads_table(cells):
                    break
        self.above[position] = out
        return out

    def same_cell_line(self, a: Span, b: Span) -> bool:
        """`a` is directly above `b`, in the same column of the same table."""
        return any(s <= a[0] and a[1] <= e for s, e in self.cells_above(b[0]))

    def column_date(self, value: Span) -> tuple[set[str], bool] | None:
        """The date at the top of the value's column, and whether it is the only one there."""
        for s, e in self.cells_above(value[0]):
            i, j = bisect_left(self.heading_starts, s), bisect_left(self.heading_starts, e)
            if j > i:
                found = self.headings[i:j]
                return set().union(*(a or b for _, a, b in found)), len(found) == 1
        return None

    def beside_name(self, own: str, value: Span) -> bool:
        """The value's row starts with this test's name, or its column is headed by it."""
        start, _ = self.line_at(value[0])
        first = self.text.find("|", start)
        if 0 <= first < value[0]:
            def is_name(s: int, e: int) -> bool:
                return any(key == own and not re.search(r"\w", self.text[s:a] + self.text[b:e])
                           for a, b, key in self.names_in(s, e))
            return is_name(start, first) or any(is_name(s, e) for s, e in self.cells_above(value[0]))
        return False

    def handled(self, date_start: int) -> bool:
        """This date's row or column is headed "Reported", "Printed" and so on."""
        here = self.column(date_start)
        if not here:
            return False
        first = self.table_row(self.line_at(date_start)[0])[1][0]
        return bool((here[0] and _NOT_COLLECTED.search(self.text[slice(*first)].strip()))
                    or _NOT_COLLECTED.search(self.heading(date_start) or ""))

    def reads_on(self, end: int) -> str:
        """The rest of the sentence after a date, over a wrapped line."""
        rest = self.single_results[end:end + 160]
        if m := _CLAUSE_END.search(rest):
            rest = rest[:m.start()]
        first, _, more = rest.partition("\n")
        wrapped = more[:1].islower() or (first.strip(" ,:") and not _NUMBER.search(first))
        return f"{first} {more.partition(chr(10))[0]}" if wrapped else first

    def place_in_sentence(self, start: int, end: int, previous: int, led: int | None) -> None:
        """Decide whether a date after a result belongs to it ("110 g/L on 1 March") or starts something new.

        `led` is the end of an earlier date that heads this sentence, if there is one.
        """
        if self.column(start) is not None:
            return  # in a table the columns decide
        since = max(previous, start - 200)
        numbers = list(_NUMBER.finditer(self.single_results, since, start))
        if not numbers:
            return
        gap = self.single_results[numbers[-1].end():start]
        if "\0" in gap:
            return  # a target or a range comes between, so the date isn't next to a result
        rest = self.reads_on(end)
        # "\n01/03/2026: ...", "\nOn 1 March ..." or "\nSodium: 1 March ...", unless the line before runs on ("130 g/L on\n1 March").
        starts_line = re.search(r"(?<![,(])(?<!\bon)(?<!\bfrom)(?<!\bdated)[ \t]*\n\s*(?:[A-Z][^\n]*)?\Z", gap)
        if _CLAUSE_END.search(gap) or starts_line:
            # "110 g/L. 01/03/2026" and nothing more is still about the 110. "110 g/L. On 01/03/2026," is not.
            if rest.strip(" .,;:)\n") or re.match(r"\s?[,:]", rest) or re.search(r"[.;]\s+[^\W\d][^.;]*\Z", gap):
                self.opens.add(start)
            return
        if gap.rfind("(") > gap.rfind(")") or not _NUMBER.search(rest):
            return
        led = led is not None and start - led < 400 and not _CLAUSE_END.search(self.single_results[led:start])
        runs_on = not re.match(r"\s*[,;)]", rest)
        if (led or runs_on) if _NEW_CLAUSE.search(gap) else (led and runs_on):
            self.unsure.add(start)

    def date_order(self) -> tuple[bool, bool]:
        """(dates may come after their results, dates clearly come before them), from the first and last date here."""
        if len(self.headings) < 2:
            return False, False
        first, last = self.headings[0][0][0], self.headings[-1][0][1]
        lines = self.single_results[max(0, first - 100):first].split("\n")[1:]
        follow = any(_NUMBER.search(self.single_results, e, min(first, e + 60)) for _, e, _ in self.all_names[:50] if e < first)
        follow = follow or any(_NUMBER.search(line) and not _DETAIL_LINE.search(line) for line in lines)
        return follow, not follow and bool(_NUMBER.search(self.single_results, last, last + 120))

    def closes(self, value: Span, date: Span) -> bool:
        """The next thing after this value is a date at the end of a later line, as if it closed the row."""
        gap = self.single_results[value[1]:date[0]]
        return "\n" in gap and len(gap) < 120 and not _NUMBER.search(gap) and not self.text[date[1]:self.line_at(date[1])[1]].strip(" .")

    def date_roles(self) -> tuple[list[tuple[Span, set[str], set[str]]], dict[int, int]]:
        """(dates that can head the results below them, {date start: end of the number it belongs to})."""
        headings, own, labelled, collected, previous, led = [], {}, set(), False, 0, None
        for found in self.dates:
            start, end = found[0]
            before = self.single_results[max(previous, start - 60):start]
            self.place_in_sentence(start, end, previous, led)
            free = start in self.opens or start in self.unsure
            if self.handled(start):
                self.not_collected.add(start)
            elif not _NOT_COLLECTED.search(before):
                if not free and (m := _OWN_DATE.search(before)):
                    own[start] = start - len(before) + m.start()
                elif not free and re.search(r"\d[^()\n]*\([^()\n]*\Z", before):  # "160 mg/L (taken a day late, on 4/9/2026)"
                    own[start] = start
                else:
                    headings.append(found)
                    led = end
                    line_start = self.text.rfind("\n", max(0, start - 45), start) + 1 or max(0, start - 45)
                    line = self.single_results[line_start:start]
                    alone = self.text.find("\n", end, end + 12) >= 0 or end + 12 > len(self.text)
                    if _COLLECTED.search(line):
                        collected = True
                    # A label and a date with the line to themselves, not a sentence.
                    elif alone and re.fullmatch(r"\s*[^\W\d][^\d.;|]{0,40}", line) and re.search(r"[^\W\d_]{2}", re.sub(r"\b(?:date|on|results?|of|the)\b", "", line, flags=re.I)):
                        labelled.add(start)
            previous = end
        if collected:  # "Archived: 09/03/2026": whatever it means, this report says "Collected" when it means that
            headings = [h for h in headings if h[0][0] not in labelled]
        return headings, own

    def governing(self, value: Span) -> tuple[set[str], bool] | None:
        """(the dates this result can have, whether it is certain), read from the layout. None if it doesn't say."""
        value = self.cell(value)
        if top := self.column_date(value):
            return top
        # Its own date: later on its line with no other number between, or "128 g/L on" the next line.
        i, since = bisect_left(self.date_starts, value[1]), value[1]
        while i < len(self.dates) and self.date_starts[i] in self.not_collected and i < len(self.dates) - 1:
            since = self.dates[i][0][1]
            i += 1
        if i < len(self.dates) and self.date_starts[i] in self.unsure and not re.search(
                r"\n\s*\n|\d", self.single_results[value[1]:self.date_starts[i]]):
            n = bisect_left(self.heading_starts, value[0])
            before = self.headings[n - 1][1] or self.headings[n - 1][2] if n else set()
            return (self.dates[i][1] or self.dates[i][2]) | before, False
        if i < len(self.dates) and self.date_starts[i] not in self.not_collected | self.opens:
            (start, _), main, other = self.dates[i]
            gap = self.single_results[value[1]:start] if since == value[1] else self.single_results[since:start]
            if since != value[1] and "\n" in self.text[value[1]:start]:
                gap = "\n"
            linked = _LINK_TO_DATE.fullmatch(gap)
            if ("\n" not in gap or linked) and len(gap) < 120 and not _NUMBER.search(gap) and not _NOT_COLLECTED.search(gap):
                clause = re.split(r"[.;](?=\s)|\0", gap)
                if (linked or len(clause) == 1) and not any(
                        not any(s <= a and b <= t for s, t in [value]) for a, b, _ in self.names_in(value[1], start)):
                    return main or other, True
        i = bisect_left(self.heading_starts, value[0])
        if not i:
            return (self.headings[0][1] or self.headings[0][2], True) if self.headings else None
        run = [self.headings[i - 1]]
        for earlier in reversed(self.headings[:i - 1]):
            if not re.fullmatch(r"[\s|,;]{0,40}", self.text[earlier[0][1]:run[0][0][0]]):
                break
            run.insert(0, earlier)
        above = self.text.rfind("\n", 0, value[0])
        in_cell = self.column(run[-1][0][0]) is not None
        if in_cell and run[-1][0][0] < above and not _COLLECTED.search(self.text, max(0, run[-1][0][0] - 30), run[-1][0][0]):
            # A date in some other cell of a table (another row's, or a table above) proves nothing about this one.
            return set().union(*(a or b for _, a, b in run)), False
        if len(run) == 1:
            # "17/6 144/3.1; 24/6 136/4.9" dates its own groups. It says nothing certain about the lines below.
            line_start, line_end = self.line_at(run[0][0][0])
            first = bisect_left(self.heading_starts, line_start)
            grouped = i - first > 1 and value[0] > line_end and _NUMBER.search(self.single_results, run[0][0][1], line_end)
            after = self.headings[i] if i < len(self.headings) else None
            if after and (self.dates_follow or (not self.dates_lead and self.closes(value, after[0]))):
                return (run[0][1] or run[0][2]) | (after[1] or after[2]), False
            return run[0][1] or run[0][2], not grouped and run[0][0][0] not in self.unsure
        # Dates across the top of a table: with a result in every column, the position says which is which.
        name_end = self.named_at.get(value[0])
        if name_end is not None:
            cells = []
            for m in _NUMBER.finditer(self.single_results, name_end, name_end + 400):
                if any(self.unexplained(w) or re.search(r"[/%^\0]", w) for w in
                       re.split(r"[\s|]+", self.single_results[cells[-1][1] if cells else name_end:m.start()])):
                    break
                cells.append(m.span())
            if len(cells) == len(run):
                column = next((n for n, (s, t) in enumerate(cells) if s < value[1] and value[0] < t), None)
                if column is not None:
                    return run[column][1] or run[column][2], True
        return set().union(*(a or b for _, a, b in run)), False

    def page(self, position: int) -> int | None:
        i = bisect_right(self.pages, (position, float("inf"))) - 1
        return self.pages[i][1] if i >= 0 else None

    def place(self, fv: FieldValue, quote: Span | None, issue: str | None = None) -> FieldValue:
        """Set the position and page from where the quote really is, and record any issue."""
        start, end = quote or (None, None)
        page = self.page(start) if quote else None
        fv = fv.model_copy(update={"char_start": start, "char_end": end, "source_page": page or fv.source_page})
        if quote and any(s < end and start < e for s, e in self.instructions):
            fv = add_issue(fv, "instruction_text")
        return add_issue(fv, issue) if issue else fv

    def quotes(self, fv: FieldValue) -> list[Span]:
        """Everywhere the quote occurs, the page the model named first."""
        spans = _find(_phrase(fv.source_text or ""), self.text)
        return sorted(spans, key=lambda s: self.page(s[0]) != fv.source_page)

    def simple(self, fv: FieldValue, find, missing: str = "value_not_in_quote", near: Span | None = None):
        """Check one field with `find(quote_span) -> spans`; returns (field, span of the value or None)."""
        if not (fv.value or "").strip():
            return fv, None
        if not (fv.source_text or "").strip():
            return self.place(fv, None, "no_quote"), None
        quotes = self.quotes(fv)
        if not quotes:
            return self.place(fv, None, "quote_not_found"), None
        hits = [(q, hit) for q in quotes for hit in find(q)]
        if near is not None:
            quotes = sorted(quotes, key=lambda q: _distance(q, near))
            hits.sort(key=lambda h: _distance(h[1], near))
        if not hits:
            return self.place(fv, quotes[0], missing), None
        return self.place(fv, hits[0][0]).model_copy(update={"value_span": hits[0][1]}), hits[0][1]

    def contains(self, value: str):
        return lambda quote: _find(_phrase(value), self.text, quote)

    # -- demographics

    def demographics(self, demo: Demographics) -> Demographics:
        age, at = self.simple(demo.age, lambda q: [s for s, issue in self.measurements(demo.age.value, q, []) if not issue])
        if at and (self.someone_else(at) or not _AGE_NEAR.search(self.text, max(0, at[0] - 15), at[1] + 15)):
            age = add_issue(age, "not_labelled")
        ident, at = self.simple(demo.subject_id, self.contains(demo.subject_id.value or ""))
        if at:
            before = self.text[max(0, at[0] - 40):at[0]]
            lines = [line for line in before.split("\n") if line.strip()]  # a label can sit in the cell before
            label = lines[-1] if lines else ""
            labels, others = ([m.end() for m in p.finditer(label)] for p in (_ID_LABEL, _NOT_ID))
            if self.someone_else(at) or max(labels, default=-1) <= max(others, default=-1):
                ident = add_issue(ident, "not_labelled")
        dob, at = self.date(demo.date_of_birth)
        if at:
            # A label before an earlier date belongs to that date.
            earlier = [e for (_, e), _, _ in self.dates if e <= at[0]]
            if not _BIRTH.search(self.text, max([0, at[0] - 60, *earlier[-1:]]), at[0]):
                dob = add_issue(dob, "not_labelled_as_birth")
            elif self.someone_else(at):
                dob = add_issue(dob, "not_labelled")
        sex, at = self.simple(demo.sex, self.sex(demo.sex.value or "", demo.age.value or ""))
        if at and self.someone_else((at[1], at[1])):
            sex = add_issue(sex, "not_labelled")
        found = Demographics(subject_id=ident, age=age, sex=sex, date_of_birth=dob)
        return found.model_copy(update={
            name: add_issue(fv, "conflicting_values")
            for name in type(found).model_fields if (fv := getattr(found, name)).value and self.contradicted(name, fv.value)
        })

    def contradicted(self, name: str, value: str) -> bool:
        """Another labelled statement of this detail, anywhere in the document, says something else."""
        def stated(pattern):
            return [m for m in pattern.finditer(self.text) if not self.someone_else(m.span())]

        if name == "date_of_birth":
            if not (wanted := find_dates(value)):
                return False
            births = [(main | other) for span, main, other in self.dates if self.is_birth(span) and not self.someone_else(span)]
            return any(not wanted[0][1] & b for b in births)
        if name == "sex":
            ours = value.strip().lower()[:1]
            said = {"m" if next(filter(None, m.groups())).lower() in ("m", "male", "man", "boy", "gentleman") else "f"
                    for m in [*stated(_STATED_SEX), *stated(_SEX_WORDINGS)]}
            return ours in ("f", "m") and bool(said - {ours})
        if name == "age":
            # A birthday between two visits is not a contradiction.
            ours = re.match(r"\d+", value.strip())
            ages = [int(next(filter(None, m.groups()))) for m in [*stated(_STATED_AGE), *stated(_AGE_WORDINGS)]
                    if not _TUBE_BEFORE.search(self.text, max(0, m.start(m.lastindex) - 20), m.start(m.lastindex))]
            ages += [10 * (_TENS.index(m[1].lower()) + 2) + (_ONES.index(m[2].lower()) + 1 if m[2] else 0) for m in stated(_AGE_IN_WORDS)]
            return bool(ours) and any(abs(a - int(ours.group())) > 1 for a in ages)
        ids: dict[str, set[str]] = {}
        for m in stated(_STATED_ID):
            ids.setdefault(m.group(1).lower(), set()).add(m.group(2).lower().replace(" ", ""))
        ours = value.lower().replace(" ", "")
        return any(ours in found and len(found) > 1 for found in ids.values())

    def someone_else(self, at: Span) -> bool:
        """A relative or a clinician is mentioned earlier on the line."""
        return bool(_SOMEONE_ELSE.search(self.text, max(self.text.rfind("\n", 0, at[0]) + 1, at[0] - 80), at[0]))

    def sex(self, value: str, age: str):
        v = value.strip().lower()
        wanted = next((k for k in _SEX if v in (k, k[0]) or re.fullmatch(_SEX[k], v)), None)
        if wanted is None:
            return self.contains(value)
        # A bare F or M is a sex only beside a label or the age: "98.6 F" is a temperature, "MS" a disease.
        aged = rf"|(?<![\d.]){re.escape(age.strip())}\s?(?:y\w*\s?(?:old\s?)?)?[/,]?\s?" if age.strip().isdigit() else ""
        letter = re.compile(rf"(?:\b(?:sex|gender)\b\W{{0,5}}(?:\d{{1,3}}\W{{1,3}})?|^\W*{aged}"
                            rf"|\d\s?(?:yo|yrs?|years?|y)(?: old)?[\s/,]{{1,3}})(f|m)\b", re.I)
        named = re.compile(r"(?<!Temp )(?<!Temperature )\b[A-Z][a-z]+ \(([FM])\)")

        def find(quote: Span) -> list[Span]:
            labelled = self.text[slice(*quote)]
            quoted = _SEX_LABEL.sub("sex", labelled)
            said = {k for k, p in _SEX.items() if re.search(p, quoted, re.I)}
            said |= {k for k, p in _SEX_TITLE.items() if re.search(p, quoted)}
            said |= {"female" if m.group(1).lower() == "f" else "male" for m in [*letter.finditer(quoted), *named.finditer(quoted)]}
            return [quote] if said == {wanted} else []

        return find

    # -- dates

    def date(self, fv: FieldValue, near: Span | None = None, *, of_row: bool = False):
        wanted = find_dates(fv.value or "")
        swapped = False

        def find(quote: Span) -> list[Span]:
            nonlocal swapped
            exact = self.contains(fv.value or "")(quote)
            if exact or not wanted:
                return exact
            main = wanted[0][1]
            offset = quote[0]
            inside = [((s + offset, e + offset), a, b) for (s, e), a, b in find_dates(self.text[slice(*quote)])]
            hits = [span for span, a, _ in inside if main & a]
            if hits:
                return hits
            other = [span for span, _, b in inside if main & b]
            swapped = swapped or bool(other)
            return other

        checked, at = self.simple(fv, find, near=near)
        if at and swapped:
            checked = add_issue(checked, "ambiguous_date")
        if at and of_row and wanted:
            layout = self.governing(near) if near else self.any_result_date()
            if near in self.either_date:
                layout = self.either_date[near], False
            if layout and not wanted[0][1] & layout[0]:
                checked = add_issue(checked, "other_date")
            elif layout and not layout[1]:
                checked = add_issue(checked, "unclear_date")
            elif not layout and self.is_birth(at):
                checked = add_issue(checked, "other_date")
            elif not layout and len({min(m or o) for span, m, o in self.dates if not self.is_birth(span)}) > 1:
                checked = add_issue(checked, "unclear_date")
        return checked, at

    def any_result_date(self) -> tuple[set[str], bool] | None:
        """For a value that couldn't be placed: every date a result here could have.

        Certain only if there is one and it isn't written beside some other result.
        """
        usable = {*self.own_dates, *self.heading_starts}
        possible = [(main, other) for (start, _), main, other in self.dates if start in usable]
        if not possible:
            return None
        found = set().union(*(m or o for m, o in possible))
        return found, len(found) == 1 and bool(self.headings)

    def is_birth(self, at: Span) -> bool:
        i = bisect_left(self.date_starts, at[0])
        return bool(_BIRTH.search(self.text, max(0, at[0] - 40, self.dates[i - 1][0][1] if i else 0), at[0]))

    # -- vitals and labs

    def measurements(self, value: str | None, quote: Span, skip: list[Span], half: int | None = None) -> list[tuple[Span, str | None]]:
        """(span, issue) wherever the quote states this value as a result in its own right."""
        value = (value or "").translate(_SAME_LENGTH).strip()
        pair, number = _PAIR.fullmatch(value), _VALUE.fullmatch(value)
        rest = (pair or number).groups()[-1].strip() if (pair or number) else ""
        # "1:80", "3+" and "5-10" aren't plain numbers: they must appear as written.
        if rest and not re.match(r"[a-z%°/]", rest, re.I):
            pair = number = None
        if (pair or number) and rest and not _unit_spans(rest, self.text, quote):
            return []

        def usable(span: Span) -> bool:
            return not any(s < span[1] and span[0] < e for s, e in skip)

        if pair:
            a, b = (re.escape(g) for g in pair.groups()[:2])
            spans = _find(rf"(?<![\d./]){a}\s*/\s*{b}(?![\d/]|\.\d)", self.results, quote)
            limited = [(s, _COMPARATOR_BEFORE.search(self.text, max(0, s[0] - 20), s[0])) for s in spans if usable(s)]
            return [(s, "comparator_mismatch" if limit else None) for s, limit in limited]
        if not number:
            out = []
            for s in _find(_phrase(value), self.text, quote):
                negated = _NEGATION_BEFORE.search(self.text, max(0, s[0] - 20), s[0])
                denied = not _SAYS_NO.search(value) and _NEGATION_AFTER.match(self.text, s[1])
                out.append((s, "negated" if negated or denied else None))
            return [h for h in out if usable(h[0])]

        comparator, sign, digits, _ = number.groups()
        out = []
        for m in _NUMBER.finditer(self.single_results, *quote):
            start, end = m.span()
            if _decimal(m.group()) != _decimal(digits) or not usable(m.span()):
                continue
            cell = self.cell(m.span())
            if cell != m.span() and half != (0 if start == cell[0] else 1):
                continue  # half of a pair such as 138/86, and not the half this row is about
            before = self.text[max(0, start - 20):start]
            if bool(re.search(r"(?:\A|[^\w)-])-\Z", before)) != bool(sign):
                continue
            found = _COMPARATOR_BEFORE.search(before)
            same = _same_comparator(found.group(1) if found else None, comparator)
            out.append((m.span(), None if same else "comparator_mismatch"))
        return out

    def cell(self, at: Span) -> Span:
        """The whole of 138/86 when `at` is one half of it."""
        start, end = at
        if self.in_list(at):
            return at
        if m := re.search(r"\d+\s?/\s?$", self.text[max(0, start - 7):start]):
            start -= len(m.group())
        if m := re.match(r"\s?/\s?\d+", self.text[end:end + 7]):
            end += m.end()
        return start, end

    def names_in(self, start: int, end: int) -> list[tuple[int, int, str]]:
        """Every reported test name that lies wholly inside this stretch of text."""
        i, out = bisect_left(self.all_names, (start, 0, "")), []
        while i < len(self.all_names) and self.all_names[i][0] < end:
            if self.all_names[i][1] <= end:
                out.append(self.all_names[i])
            i += 1
        return out

    def own_names(self, own: str) -> list[Span]:
        """Where this name occurs, but not as part of a longer one ("Lymphocytes" inside "Lymphocytes %")."""
        return [
            (s, e) for s, e in self.names.get(own, [])
            if not any(key != own and a <= s and e <= b and (a, b) != (s, e)
                       for a, b, key in self.names_in(max(0, s - self.longest), e + self.longest))
        ]

    @staticmethod
    def unexplained(word: str) -> bool:
        """Contains a letter, and isn't a unit or a word that can sit beside a result. K, T4 and A1c count."""
        return bool(re.search(r"[^\W\d_]", word)) and not re.search(r"[/%^]", word) and word.lower() not in _PLAIN

    def before_name(self, start: int) -> tuple[bool, bool]:
        """(the line up to this name puts the result in doubt, an unexplained word sits right before the name)."""
        line = self.single_results[max(self.text.rfind("\n", 0, start) + 1, start - 120):start]
        sentence = re.split(r"[.;](?=\s)", line)[-1]
        since_result = _NUMBER.split(sentence)[-1]
        doubt = _NOT_THIS.search(sentence) or _DOUBT.search(since_result)
        clause = re.split(r"[,:|()\0]", since_result)[-1]
        return bool(doubt), any(self.unexplained(w.strip(".-*'\"")) for w in clause.split())

    def between(self, own: str, start: int, end: int, *, after_value: bool = False) -> str | None:
        """What the text between a name and its value (or a value and its unit) says about whether they belong together."""
        inside = self.names_in(start, end)
        mine = [(a, b) for a, b, key in inside if key == own]
        if any(key != own and not any(s <= a and b <= e for s, e in mine) for a, b, key in inside):
            return "other_row"
        gap = re.sub(r"\([^()]{0,60}\)", " ", self.single_results[start:end])
        numbers = list(_NUMBER.finditer(gap))
        # After another result, any unexplained word is probably the next test's name, reported or not.
        # Between a value and its unit there should be no such word at all.
        words = re.split(r"[\s|:;,=()\0]+", gap[numbers[-1].end():] if numbers and not after_value else gap)
        unknown = [w for w in (w.strip(".-*'\"") for w in words)
                   if self.unexplained(w)]
        if numbers:
            return "other_row" if unknown else "several_values"
        return "loose_match" if unknown else None

    def in_doubt(self, end: int) -> bool:
        """The result is followed, before the next one, by words such as CANCELLED or "last month"."""
        for n, line in enumerate(self.single_results[end:end + 120].split("\n")[:4]):
            stop = re.search(rf"\0|{_NUMBER.pattern}", line)
            if n == 0 and _DOUBT.search(line[:stop.start()] if stop else line):
                return True
            if n and _DOUBT_CELL.fullmatch(line):
                return True
            if stop or (n and line.strip() and not re.fullmatch(r"\s*(?:[HL*]+|\S*[/%]\S*|\w{1,5})\s*", line)):
                return False
        return False

    def retracted(self, own: str, at: Span) -> bool:
        """Another sentence names this test and this number, and says it was wrong."""
        number = self.text[slice(*at)]
        if not re.search(r"\d", number):
            return False
        for n, m in enumerate(re.finditer(rf"(?<![\d.,]){re.escape(number)}(?!\d|[.,]\d)", self.results)):
            if n > 50:
                break
            if m.start() == at[0]:
                continue
            before = re.split(r"[.;]\s", self.text[max(0, m.start() - 60):m.start()])[-1]
            sentence = re.split(r"[.;](?=\s)|\n\s*\n", self.text[m.end():m.end() + 160])[0]
            if _RETRACTED.search(sentence) and any(key == own for *_, key in self.names_in(m.start() - len(before), m.start())):
                return True
        return False

    def in_list(self, at: Span) -> bool:
        """One of three or more numbers joined by slashes: 138/4.1/88. (Two are a pair, such as a blood pressure.)"""
        near = self.text[max(0, at[0] - 30):at[1] + 30]
        start = min(30, at[0])
        return any(m.start() <= start < m.end() for m in re.finditer(r"\d+(?:\.\d+)?(?:\s?/\s?\d+(?:\.\d+)?){2,}", near))

    def cut_short(self, at: Span, unit: str) -> bool:
        more = _MORE.match(self.text, at[1])
        if more and "10" in more.group():
            return "10" not in unit_key(unit)
        return bool(more) or self.text[max(0, at[0] - 1):at[0]] == "+"

    def row(self, name: FieldValue, value: FieldValue, when: FieldValue, unit: str):
        """Check a row's name and value together: the value has to follow this name, not another."""
        pattern = _name_pattern(name.value or "")
        words = set(re.findall(r"\w{2,}", _spelling(name.value or "")))
        own = name_key(name.value)
        anywhere = self.own_names(own)
        starts, ends = [n[0] for n in anywhere], [n[1] for n in anywhere]
        placed: dict[int, bool] = {}

        def find_name(quote: Span) -> list[Span]:
            hits = _find(pattern, self.text, quote)
            if not hits and words and words <= set(re.findall(r"\w{2,}", _spelling(self.text[slice(*quote)]))):
                hits = [(quote[0], quote[0])]
            return hits

        hits: list[tuple[Span, Span, str | None]] = []
        quotes = self.quotes(value) if (value.value or "").strip() and (value.source_text or "").strip() else []
        for q in quotes:
            # Digits inside a name ("25-OH Vitamin D") are not a result.
            near = anywhere[max(0, bisect_right(ends, q[0])):bisect_left(starts, q[1])]
            hits += [(q, span, issue) for span, issue in self.measurements(value.value, q, near, _HALVES.get(own))]

        at: Span | None = None
        incomplete = False
        if not (value.value or "").strip():
            checked = value
        elif not quotes:
            missing = "quote_not_found" if (value.source_text or "").strip() else "no_quote"
            checked = self.place(value, None, missing)
        elif not hits:
            checked = self.place(value, quotes[0], "value_not_in_quote")
        else:
            date_quotes = sorted(self.quotes(when)) if (when.source_text or "").strip() else []
            date_starts = [d[0] for d in date_quotes]

            def cost(hit):
                span = hit[1]
                i = bisect_right(ends, span[0])  # the last time the name comes before the value
                gap = span[0] - ends[i - 1] if i else len(self.text)
                if span[0] not in placed:
                    placed[span[0]] = len(placed) < 200 and self.beside_name(own, span)
                return (hit[2] is not None, not placed[span[0]], self.dated_otherwise(span, when) if placed[span[0]] else False, gap, (own, span) in self.taken,
                        min((_distance(d, span) for d in date_quotes[max(0, bisect_left(date_starts, span[0]) - 1):][:2]), default=0))

            quote, at, issue = min(hits, key=cost)
            quote, at, issue = self.right_column((quote, at, issue), hits, ends, when)
            self.taken.add((own, at))
            start, end = self.cell(at)
            checked = self.place(value, quote, issue).model_copy(update={"value_start": at[0], "value_span": at})
            i = bisect_right(ends, start)
            # Reports put the name first. Where it doesn't come first, look back for the name of the row above.
            in_table = self.beside_name(own, at)
            dated = in_table and self.column(at[0]) and self.governing(at)
            if in_table and (self.heads_column(own, at) or (dated and dated[1] and self.column_date(self.cell(at)))):
                # The table itself says which test and date this cell is for.
                found = "loose_match" if not self.heads_column(own, at) and self.words_between(at) else None
            else:
                in_table = False
                found = self.between(own, ends[i - 1], start) if i else (
                    "other_row" if any(k != own for *_, k in self.names_in(max(0, start - 40), start)) else "loose_match")
            if found:
                checked = add_issue(checked, found)
            elif not in_table and (self.beside_another(start, end) or self.in_list(at)):
                checked = add_issue(checked, "several_values")
                # "17/03 142/3.2/133; 07/04 139/3.5/142": the same number stands under two dates.
                line = self.line_at(at[0])
                dates = [found[0] for _, span, problem in hits[:20] if not problem and line[0] <= span[0] < line[1]
                         and (found := self.governing(span))]
                if any(d != dates[0] for d in dates):
                    self.either_date[at] = set().union(*dates)
            if self.cut_short(at, unit):
                checked = add_issue(checked, "cut_short")
            doubt, unexplained = self.before_name(starts[i - 1]) if i else (False, False)
            old = any(_DOUBT.search(self.text, *c) or _NOT_THIS.search(self.text, *c) for c in self.cells_above(at[0]))
            old = old or self.not_current(own, at)
            if doubt or old or self.in_doubt(end) or self.retracted(own, at):
                checked = add_issue(checked, "in_doubt")
            if i:
                qualifier = _QUALIFIER_AFTER.match(self.text, ends[i - 1])
                incomplete = unexplained or (
                    bool(qualifier) and qualifier.group(1).lower() not in _spelling(name.value or ""))
                incomplete = incomplete or self.described_elsewhere(name.value or "", at)
                if incomplete:  # the value belongs to the longer name too
                    checked = add_issue(checked, "name_incomplete")

        named, _ = self.simple(name, find_name, "name_not_in_quote", near=at)
        # Every place this name occurs is part of a longer reported name: "Albumin" in "Pre-albumin".
        incomplete = incomplete or bool(at and pattern and not anywhere and _find(pattern, self.text))
        return (add_issue(named, "name_incomplete") if incomplete else named), checked, at

    def heads_column(self, own: str, value: Span) -> bool:
        return any(self.same_cell_line((a, b), value) for a, b in self.own_names(own))

    def dated_otherwise(self, span: Span, when: FieldValue) -> bool:
        wanted, layout = find_dates(when.value or ""), self.governing(span)
        return bool(wanted and layout and not wanted[0][1] & layout[0])

    def right_column(self, best, hits: list, ends: list[int], when: FieldValue):
        """When a table row repeats a value (0.31 | 0.31), take the one under this row's date."""
        row = bisect_right(ends, best[1][0])
        if not row:
            return best
        same = [h for h in hits if h[2] is None and h[1][0] >= ends[row - 1] and h[1][0] < ends[row - 1] + 400
                and bisect_right(ends, h[1][0]) == row][:20]
        for _, span, _ in [best, *same]:
            self.named_at[self.cell(span)[0]] = ends[row - 1]
        wanted = find_dates(when.value or "")
        if len({h[1] for h in same}) > 1 and wanted:
            for hit in same:
                layout = self.governing(hit[1])
                if layout and layout[1] and wanted[0][1] & layout[0]:
                    return hit
        return best

    def beside_another(self, start: int, end: int) -> bool:
        """The next thing after this value, units and flags aside, is another number."""
        limited = bool(_COMPARATOR_BEFORE.search(self.text, max(0, start - 14), start))
        after = self.single_results[end:end + 40].replace("->", " ").replace("→", " ")
        for word in re.split(r"[\s|,;()]+", after)[:6]:
            if number := _LONE_NUMBER.fullmatch(word):
                # "3 <5" is a result and its limit; "3 5" is two results.
                return end + 40 >= len(self.text) or not after.endswith(word) if not number.group(1) else limited
            if word and (self.unexplained(word) or "\0" in word):
                return False
        return False

    def time_of(self, position: int | None) -> str | None:
        """The clock time on the value's own line, which makes it a separate sample."""
        if position is None:
            return None
        start, end = self.text.rfind("\n", 0, position) + 1, self.text.find("\n", position)
        times = re.findall(r"\b\d{1,2}:\d{2}\b", self.text[start:end if end >= 0 else len(self.text)][:300])
        return times[0] if len(times) == 1 else None

    def attached(self, fv: FieldValue, find, own: str, at: Span | None) -> FieldValue:
        """A unit or reference range: supported by its quote, and on the same row as the value."""
        in_table = bool(at and self.column(at[0]))

        def nearest(quote: Span) -> list[Span]:
            hits = find(quote)
            return in_table and [h for h in hits if self.same_cell_line(h, at)] or hits

        checked, span = self.simple(fv, nearest, near=at)
        if span and own and not at and not any(n[0] < checked.char_end and checked.char_start < n[1] for n in self.own_names(own)):
            return add_issue(checked, "loose_match")  # the value couldn't be placed, so nothing ties this to its row
        if span and at and own and self.same_cell_line(span, at):
            return checked  # units along the top of the table
        if span and in_table and self.line_at(span[0]) != self.line_at(at[0]) and self.column(span[0]):
            return add_issue(checked, "other_row")
        if span and at and own:
            start, end = self.cell(at)
            gap = (end, span[0]) if end <= span[0] else (span[1], start)
            found = self.between(own, *gap, after_value=True) if gap[0] < gap[1] else None
            if span[1] <= start and not found:
                # Units listed before the results: "Na/K/Cr (mmol/L, mmol/L, umol/L)". Only the first is surely this test's.
                i = bisect_right([n[1] for n in self.own_names(own)], span[0])
                named = self.own_names(own)[i - 1][1] if i else span[0]
                if "," in self.text[named:span[0]][:200] or self.names_in(named, span[0]) or "/" in self.text[named:named + 1]:
                    found = "loose_match"
            if found and (found != "several_values" or span[1] <= start):  # one unit often follows a run of results
                checked = add_issue(checked, found)
        return checked

    def reference_range(self, value: str):
        """The same limits, however they are joined: 11.5-15.5, (11.5 - 15.5), 11.5 to 15.5 or two columns."""
        text = value.translate(_SAME_LENGTH).strip().strip("()[]")
        limits = re.fullmatch(rf"\s*({_NUM})\s*(?:-|to)\s*({_NUM})\s*(.*)", text, re.S)
        if not limits:
            return self.contains(text)
        low, high, rest = limits.groups()
        pattern = rf"(?<![\d.,]){re.escape(low)}(?:\s*(?:-|to)\s*|[\s|]+){re.escape(high)}(?!\d|[.,]\d)"

        def find(quote: Span) -> list[Span]:
            hits = _find(pattern, self.text, quote)
            return hits if not rest or _unit_spans(rest, self.text, quote) else []

        return find


def _flag_disagreements(rows: list, name: str, check: _Checker) -> list:
    """Different results for one test on one date can't both be used without someone deciding."""
    groups: dict[tuple, list[int]] = {}
    for i, row in enumerate(rows):
        if (row.value.value or "").strip():
            day = find_dates(row.date.value or "")
            key = (name_key(getattr(row, name).value), min(day[0][1], default="") if day else "", unit_key(row.unit.value or ""))
            groups.setdefault(key, []).append(i)
    out = list(rows)
    for members in groups.values():
        said = {str(_decimal(v)) if _VALUE.fullmatch(v) and _decimal(v) is not None else v.lower()
                for v in (rows[i].value.value.strip() for i in members)}
        if len(said) < 2:
            continue
        times = [check.time_of(rows[i].value.value_start) for i in members]
        if None in times or len(set(times)) < len(times):
            for i in members:
                out[i] = out[i].model_copy(update={"value": add_issue(out[i].value, "conflicting_results")})
    return out


def _flag_undated(rows: list, check: _Checker) -> list:
    """A result without a date, in a report that has dates: the reviewer needs to see that something is missing."""
    if not check.any_result_date():
        return rows
    return [r.model_copy(update={"value": add_issue(r.value, "no_date")})
            if ((r.value.value or "").strip() or "no_value" in r.value.issues) and not (r.date.value or "").strip() else r for r in rows]


def _flag_valueless(labs: list[Lab]) -> list[Lab]:
    """A test with no result keeps an empty value for a reviewer to fill, which points at the test's name on the page."""
    def empty(name: FieldValue) -> FieldValue:
        return add_issue(FieldValue(source_page=name.source_page, source_text=name.source_text,
                                    char_start=name.char_start, char_end=name.char_end), "no_value")

    return [x.model_copy(update={"value": empty(x.test_name)})
            if (x.test_name.value or "").strip() and not (x.value.value or "").strip() else x for x in labs]


def _flag_scanned(record: ClinicalRecord, pages: set[int], scan_check=None) -> ClinicalRecord:
    """OCR can misread a page (4.1 read as 41, or a lost "not") and the quote will agree, so a person checks.

    `scan_check(lab)` can clear a lab row that two readings of the page agree on: see review.py.
    """
    def check(fv: FieldValue) -> FieldValue:
        return add_issue(fv, "scanned") if fv.source_page in pages and (fv.value or "").strip() else fv

    def check_lab(lab: Lab) -> Lab:
        on_scan = any(getattr(lab, n).source_page in pages for n in type(lab).model_fields if (getattr(lab, n).value or "").strip())
        if not on_scan:
            return lab
        problem, checks = scan_check(lab) if scan_check else ("scanned", {})
        # A lost value already says so. Its row is still checked, because a reviewer completes it by typing the number.
        value = add_issue(lab.value, problem) if problem and (lab.value.value or "").strip() else lab.value
        # The row's other fields can be the misread ones, so they are flagged as well as the result.
        others = {n: add_issue(getattr(lab, n), "scan_unclear") for n in checks.pop("doubtful", []) if n != "value"} if problem else {}
        return lab.model_copy(update={"value": value.model_copy(update={"decision": checks}), **others})

    demo = record.demographics
    return ClinicalRecord(
        demographics=demo.model_copy(update={n: check(getattr(demo, n)) for n in type(demo).model_fields}),
        vitals=[v.model_copy(update={"value": check(v.value)}) for v in record.vitals],
        labs=[check_lab(x) for x in record.labs],
    )


def check_record(record: ClinicalRecord, full_text: str, *, scanned_pages: set[int] = frozenset(), scan_check=None) -> ClinicalRecord:
    """Verify every field against the document and set its real position. Failures are capped and explained."""
    names = [v.type.value or "" for v in record.vitals] + [lab.test_name.value or "" for lab in record.labs]
    check = _Checker(full_text, names)

    vitals = []
    for v in record.vitals:
        kind, value, at = check.row(v.type, v.value, v.date, v.unit.value or "")
        unit = v.unit.value or ""
        vitals.append(Vital(
            type=kind, value=value,
            unit=check.attached(v.unit, lambda q, u=unit: _unit_spans(u, check.text, q), name_key(v.type.value), at),
            date=check.date(v.date, near=at, of_row=True)[0],
        ))
    labs = []
    for lab in record.labs:
        test, value, at = check.row(lab.test_name, lab.value, lab.date, lab.unit.value or "")
        own, unit, ref = name_key(lab.test_name.value), lab.unit.value or "", lab.reference_range.value or ""
        labs.append(Lab(
            test_name=test, value=value,
            unit=check.attached(lab.unit, lambda q, u=unit: _unit_spans(u, check.text, q), own, at),
            reference_range=check.attached(lab.reference_range, check.reference_range(ref), own, at),
            date=check.date(lab.date, near=at, of_row=True)[0],
        ))
    checked = ClinicalRecord(
        demographics=check.demographics(record.demographics),
        vitals=_flag_undated(_flag_disagreements(vitals, "type", check), check),
        labs=_flag_undated(_flag_valueless(_flag_disagreements(labs, "test_name", check)), check),
    )
    return _flag_scanned(checked, scanned_pages, scan_check) if scanned_pages else checked
