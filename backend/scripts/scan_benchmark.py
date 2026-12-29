"""How safely can results read from a scan skip review? (no PHI, no database)

    # free: a stand-in reader copies what OCR read, so every error is OCR's. Draws the curve for tuning.
    python -m scripts.scan_benchmark --reports 160 --first-seed 1000
    # free, once: the fixed rule on fonts and scan damage that were never used for tuning
    python -m scripts.scan_benchmark --reports 240 --open-test
    # free: repeat that test on the current code. It never replaces the first result, and nothing may be tuned on it
    python -m scripts.scan_benchmark --reports 300 --open-test --recheck
    # billed: a real model reads the scans, stopping before the limit
    python -m scripts.scan_benchmark --reports 24 --first-seed 5000 --open-test --model claude-sonnet-5-6 --max-cost 2

Needs Tesseract, and macOS for the test fonts. Its answers differ between Tesseract versions, so CI doesn't run it.
"""

from __future__ import annotations

import argparse
import io
import json
import random
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.pipeline.evidence import check_record  # noqa: E402
from app.pipeline.extract import extract_text  # noqa: E402
from app.pipeline.normalize import normalize_clinical_record  # noqa: E402
from app.pipeline.review import DECISION_VERSION, MIN_OCR_CONFIDENCE, scan_check  # noqa: E402
from app.pipeline.validate_fields import validate_clinical_record  # noqa: E402
from app.schemas import ClinicalRecord, FieldValue, Lab  # noqa: E402
from scripts.scoring import _wilson, score  # noqa: E402
from scripts.synthetic_rows import ANALYTES, _d, _header, _Page, _panel, _patient, _render, _value  # noqa: E402
from scripts.synthetic_rows import lab as true_lab  # noqa: E402

RESULT = Path(__file__).resolve().parents[1] / "benchmarks" / "scan-test-result.json"
_MAC = "/System/Library/Fonts/Supplemental"
FONTS = {
    "validation": ["Helvetica", "Times-Roman", "Courier", "Helvetica-Bold"],
    "test": ["Verdana", "Georgia", "Arial Narrow", "Trebuchet MS", "Tahoma"],
}
DAMAGE = {"validation": ["speckle", "blur", "low resolution", "clean"], "test": ["fax", "faded", "shadow", "smeared", "clean"]}


# Remarks that make a result unusable. Reporting it as if they weren't there is an error.
REMARKS = {"validation": ["haemolysed, do not use", "sample NOT suitable", "cancelled", "not valid"],
           "test": ["clotted - ignore", "wrong tube", "no result: old sample", "NOT this patient", "retracted by lab"]}


def _remarks(rng, p, split: str):
    """The panel with limits such as < 5 and > 1000, and remarks after some results."""
    page = _Page()
    demo = _header(page, p)
    collected = f"Collected: {_d(p['seen'])}"
    page.line(collected)
    page.row((56, "Test"), (200, "Result"), (265, "Units"), (330, "Reference"), (410, "Remark"))
    labs = []
    for name, low, high, places, unit, ref in rng.sample(ANALYTES, 14):
        value, remark, kind = _value(rng, (name, low, high, places)), "", rng.random()
        if kind < 0.25:
            value = rng.choice("<>") + rng.choice(("", " ")) + value
        elif kind < 0.5:
            remark = rng.choice(REMARKS[split])
        page.row((56, name), (200, value), (265, unit), (330, ref), (410, remark))
        if not remark:
            quote = f"{name} {value} {unit} {ref}"
            labs.append(true_lab(name, value.replace(" ", ""), unit, ref, p["seen"].isoformat(), quote=quote, when_quote=collected))
    return [page], ClinicalRecord(demographics=demo, labs=labs)


def _dated(rng, p, split: str):
    """Two dates side by side with a reference range, and gaps."""
    page = _Page()
    demo = _header(page, p)
    dates = [p["seen"] - timedelta(days=rng.randint(20, 200)), p["seen"]]
    page.row((56, "Test"), (200, _d(dates[0])), (275, _d(dates[1])), (350, "Units"), (430, "Reference"))
    labs = []
    for analyte in rng.sample(ANALYTES, 12):
        name, *_, unit, ref = analyte
        values = [_value(rng, analyte), _value(rng, analyte)]
        if rng.random() < 0.4:
            values[rng.randrange(2)] = ""
        page.row((56, name), (200, values[0]), (275, values[1]), (350, unit), (430, ref))
        labs += [true_lab(name, v, unit, ref, d.isoformat(), quote=name, when_quote=_d(d)) for v, d in zip(values, dates) if v]
    return [page], ClinicalRecord(demographics=demo, labs=labs)


LAYOUTS = {"panel": lambda rng, p, split: _panel(rng, p), "remarks": _remarks, "dated": _dated}


def damaged(pdf: bytes, kind: str, rng: random.Random) -> bytes:
    import fitz
    from PIL import Image, ImageChops, ImageFilter

    out = fitz.open()
    for page in fitz.open(stream=pdf, filetype="pdf"):
        scale = {"low resolution": 1.7, "fax": 2.8}.get(kind, 2.5)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples).rotate(rng.uniform(-1.2, 1.2), Image.BICUBIC, fillcolor=255)
        quality = 60
        if kind == "speckle":
            img, px = img.filter(ImageFilter.GaussianBlur(0.6)), None
            px = img.load()
            for _ in range(img.width * img.height // 900):
                px[rng.randrange(img.width), rng.randrange(img.height)] = rng.choice((0, 255))
        elif kind == "blur":
            img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.9, 1.4)))
        elif kind == "fax":  # black or white only
            cut = rng.randint(110, 190)
            img = img.filter(ImageFilter.GaussianBlur(0.5)).point(lambda v: 255 if v > cut else 0)
        elif kind == "faded":  # thin, pale strokes, which is how points disappear
            img = img.filter(ImageFilter.GaussianBlur(0.8)).point(lambda v: min(255, int(150 + v * 0.42)))
        elif kind == "shadow":
            shade = Image.linear_gradient("L").rotate(rng.choice((0, 90, 180, 270))).resize(img.size).point(lambda v: 110 + v * 145 // 255)
            img = ImageChops.multiply(img.filter(ImageFilter.GaussianBlur(0.6)), shade)
        elif kind == "smeared":
            img, quality = Image.blend(img, ImageChops.offset(img, rng.choice((1, 2)), 0), 0.45), 25
        jpg = io.BytesIO()
        img.save(jpg, format="JPEG", quality=quality)
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, stream=jpg.getvalue())
    return out.tobytes()


def make_scan(split: str, seed: int) -> tuple[bytes, ClinicalRecord, dict]:
    rng = random.Random(f"scan-{split}-{seed}")
    font, kind = rng.choice(FONTS[split]), rng.choice(DAMAGE[split])
    layout = rng.choice(list(LAYOUTS))
    pages, truth = LAYOUTS[layout](rng, _patient(rng), split)
    if split == "test":
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        pdfmetrics.registerFont(TTFont(font, f"{_MAC}/{font}.ttf"))
    return damaged(_render(pages, font), kind, rng), truth, {"font": font, "damage": kind, "layout": layout}


_NAMES = [(tuple(a[0].split()), a[0]) for a in ANALYTES]


def copied(text: str) -> ClinicalRecord:
    """What a reader that only copies would report: every row as OCR has it, mistakes included, remarks ignored.

    Rows are found from the text alone. A name within a letter or two of a known test is reported as OCR spelt it.
    """
    lines, labs = text.split("\n"), []

    def fv(value: str | None, quote: str) -> FieldValue:
        return FieldValue(value=value, confidence=0.95, source_text=quote) if value else FieldValue()

    def iso(shown: str) -> str:
        return "-".join(reversed(shown.split("/")))

    header = next(((x, d) for x in lines if len(d := re.findall(r"\d{2}/\d{2}/\d{4}", x)) == 2), None)
    collected = next(((x, d) for x in lines if "ollected" in x and (d := re.findall(r"\d{2}/\d{2}/\d{4}", x))), None)
    for line in lines:
        words = line.replace("|", " ").split()
        name = next((" ".join(words[:n]) for n in (3, 2, 1) if len(words) > n and any(
            len(known) == n and SequenceMatcher(None, " ".join(words[:n]).lower(), full.lower()).ratio() > 0.85 for known, full in _NAMES)), None)
        if name is None:
            continue
        unit = re.search(r"\S*/\S+|\b(?:fL|pg|Pg|fl)\b", " ".join(words[len(name.split()):]))
        limits = re.findall(r"(?<!\S)[\d.]+-[\d.]+(?!\S)", line)
        shared = {"test_name": fv(name, line), "unit": fv(unit and unit.group(), line), "reference_range": fv(limits[-1] if limits else None, line)}
        if header and "|" in line:  # the column says which date
            cells, heads = [c.strip() for c in line.split("|")], [c.strip() for c in header[0].split("|")]
            for shown in header[1]:
                at = next((i for i, h in enumerate(heads) if shown in h), None)
                if at is not None and at < len(cells) and re.search(r"\d", cells[at]):
                    labs.append(Lab(value=fv(cells[at], line), date=fv(iso(shown), header[0]), **shared))
            continue
        value = re.match(r"\s*([<>≤≥]?\s*\S*\d\S*)", " ".join(words[len(name.split()):]))
        if value and not header:
            labs.append(Lab(value=fv(re.sub(r"\s", "", value[1]).strip(";,"), line),
                            date=fv(iso(collected[1][0]) if collected else None, collected[0] if collected else ""), **shared))
    return ClinicalRecord(labs=labs)


RULES = {"certainty only": {"second_read": False, "decimals": False}, "two reads": {"decimals": False}, "two reads + decimals": {}}
CUTS = (0, 50, 60, 70, 80, 85, 90, 93, 95, 96)


def finish(record: ClinicalRecord, text: str, pages, check) -> ClinicalRecord:
    record = normalize_clinical_record(record, text)
    return validate_clinical_record(check_record(record, text, scanned_pages=pages.scanned_pages, scan_check=check))


def one(job: tuple[str, int, bool]) -> dict:
    """Score one scan under every rule, or only the fixed one."""
    split, seed, every = job
    pdf, truth, about = make_scan(split, seed)
    truth = ClinicalRecord(labs=truth.labs)  # patient details on a scan always go to review
    pages = extract_text(pdf)
    text = pages.full_text
    reply = copied(text)
    out = {"seed": seed, **about, "scores": {}}
    todo = [(r, c, {**o, "min_confidence": c}) for r, o in RULES.items() for c in CUTS] if every else [("fixed", MIN_OCR_CONFIDENCE, {})]
    for rule, cut, options in todo:
        out["scores"][rule, cut] = score(truth, finish(reply, text, pages, scan_check(pages, **options)))
    return out


def rows_of(document) -> list[tuple[bool, list[str]]]:
    """(skipped review, what is wrong) for each reported row. A row skips review when none of its fields is flagged."""
    rows: dict[str, list] = {}
    for f in document.fields:
        rows.setdefault(f.path.split(".")[0], []).append(f)
    out = []
    for fields in rows.values():
        if any(f.path.endswith(".value") and (f.got or "").strip() for f in fields):
            out.append((not any(f.flagged for f in fields),
                        [f"{f.path.split('.')[1]} {f.truth!r} read as {f.got!r}" for f in fields if not f.correct]))
    return out


def show(label: str, documents: list) -> dict:
    """The headline counts whole rows: a right number with a wrong unit, name, date or range is a wrong row."""
    skipped = [[bool(wrong) for skips, wrong in rows_of(d) if skips] for d in documents]
    part, whole, read = sum(map(sum, skipped)), sum(map(len, skipped)), sum(d.rows for d in documents)
    low = high = rate = None
    if whole:
        rate = part / whole
        low, high = _wilson(part, whole)
        if part:  # rows on one page aren't independent, so whole reports are resampled
            rng, rates = random.Random(7), []
            for _ in range(2000):
                picked = rng.choices(skipped, k=len(skipped))
                rates.append(sum(map(sum, picked)) / max(sum(map(len, picked)), 1))
            rates.sort()
            low, high = min(low, rates[50]), max(high, rates[1949])
    print(f"  {label:32} {whole:5}/{read:<5} rows skip review  {part:3} wrong"
          + (f"  ({100 * rate:.2f}%, 95% {100 * low:.2f} to {100 * high:.2f}%)" if whole else ""))
    return {"skipped": whole, "rows": read, "wrong": part, "low": low, "high": high}


def ask_model(a, split: str) -> list[dict]:
    from app.config import get_settings
    from app.pipeline import llm
    from app.pipeline.providers import registry
    from app.pipeline.providers.router import ModelRouter, ProviderChoice
    from concurrent.futures import ThreadPoolExecutor
    from scripts.row_benchmark import Meter, metered

    settings = get_settings()
    settings.llm_stub = False
    meter, saved, original = Meter(a.max_cost), {}, registry.call_provider
    registry.call_provider = metered(original, meter, saved)

    def read(seed: int) -> dict:
        pdf, truth, about = make_scan(split, seed)
        pages = extract_text(pdf)
        record, *_ = llm.extract_clinical_record(pages.full_text, "lab_report", router=ModelRouter([ProviderChoice("anthropic", a.model)]),
                                                 scanned_pages=pages.scanned_pages, scan_check=scan_check(pages))
        truth.demographics = record.demographics  # always reviewed on a scan, so not scored here
        return {"seed": seed, **about, "scores": {("fixed", MIN_OCR_CONFIDENCE): score(truth, record)}}

    out = []
    try:
        with ThreadPoolExecutor(4) as pool:
            for job in [pool.submit(read, s) for s in range(a.first_seed, a.first_seed + a.reports)]:
                try:
                    out.append(job.result())
                except Exception as exc:  # keep what was paid for
                    print(f"  not scored: {type(exc).__name__}: {exc}"[:300])
    finally:
        registry.call_provider = original
    print(f"  cost ${meter.spent:.3f} in {meter.calls} calls")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--reports", type=int, default=120)
    ap.add_argument("--first-seed", type=int, default=0)
    ap.add_argument("--open-test", action="store_true", help="score the fixed rule on the test fonts and damage")
    ap.add_argument("--recheck", action="store_true", help="with --open-test: repeat the opened test without saving over its result")
    ap.add_argument("--model", default="", help="billed: a real model reads the scans")
    ap.add_argument("--max-cost", type=float)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.model and a.max_cost is None:
        ap.error("--model is billed, so it needs --max-cost")
    split, started = "test" if a.open_test else "validation", time.monotonic()
    if a.open_test and not a.model and not a.recheck and RESULT.exists():
        ap.error(f"the test scans were already opened: the result is in {RESULT.name}. Use --recheck to repeat it, or make new fonts and damage")

    if a.model:
        results = ask_model(a, split)
    else:
        with ProcessPoolExecutor(a.workers) as pool:
            results = list(pool.map(one, [(split, s, not a.open_test) for s in range(a.first_seed, a.first_seed + a.reports)], chunksize=4))
    if not results:
        return 1
    print(f"{split}: {len(results)} scans, {time.monotonic() - started:.0f}s\n")
    report = {"split": split, "reports": len(results), "reader": a.model or "copies the OCR text", "version": DECISION_VERSION,
              "min_confidence": MIN_OCR_CONFIDENCE, "date": time.strftime("%Y-%m-%d"), "rules": {}}
    for key in results[0]["scores"]:
        documents = [r["scores"][key] for r in results]
        report["rules"][f"{key[0]}, certainty {key[1]:g}+"] = show(f"{key[0]}, certainty {key[1]:g}+", documents)
    # Details for the chosen rule.
    key = next(iter(results[0]["scores"])) if a.open_test else ("two reads + decimals", int(MIN_OCR_CONFIDENCE))
    for part in ("layout", "font", "damage"):
        print()
        report[part] = {n: show(n, [r["scores"][key] for r in results if r[part] == n]) for n in sorted({r[part] for r in results})}
    documents = [r["scores"][key] for r in results]
    report["row_errors"] = Counter(e for d in documents for skips, wrong in rows_of(d) if skips for e in wrong).most_common()
    report["review_reasons"] = Counter(i for d in documents for f in d.fields if f.path.endswith(".value") for i in f.issues).most_common()
    # Rows that shouldn't be there, such as cancelled results, are left out: their result is what a reviewer has to see.
    values = [f for d in documents for f in d.fields if (f.got or "").strip() and "+" not in f.path]
    left = [f for f in values if not f.flagged]
    report["fields_not_flagged"] = {"fields": len(left), "of": len(values), "wrong": sum(not f.correct for f in left)}
    print(f"\nsingle fields nobody is asked to check, rows under review included: {report['fields_not_flagged']}")
    report["not_read"] = sum(d.rows_missed for d in documents)
    print(f"\nanything wrong in a row that skipped review: {report['row_errors']}\nsent to review because: {report['review_reasons']}\n"
          f"rows not read at all: {report['not_read']}")
    if a.open_test and not a.model and not a.recheck:
        RESULT.write_text(json.dumps(report, indent=1) + "\n")
    if a.out:
        a.out.write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
