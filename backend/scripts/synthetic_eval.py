"""Field-level accuracy benchmark on synthetic clinical PDFs (no PHI, no database).

Generates N fictional reports in three layouts (labelled lines, a lab table, free-text prose) with varied
labels ("Hb" / "Haemoglobin" / "Hemoglobin", "BP", "Pulse", ...), runs each through the real pipeline
(text extraction -> classify -> extract_clinical_record -> flatten) and scores every field against the
ground truth it was generated from.

    # free, regex stub (a floor, not a real result)
    LLM_STUB=true python -m scripts.synthetic_eval --n 30
    # real model (billed): uses LLM_PROVIDER / ANTHROPIC_MODEL / ANTHROPIC_API_KEY from .env
    python -m scripts.synthetic_eval --n 30 --out eval_results.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.units import inch  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from scripts import synthetic_hard  # noqa: E402

LAYOUTS = ("lines", "table", "prose")
FIELDS = ("subject_id", "age", "sex", "date_of_birth", "bp", "heart_rate", "haemoglobin", "wbc", "creatinine")


# ---------------------------------------------------------------- generation
def make_case(rng: random.Random, layout: str, sex: str | None = None) -> dict:
    dob = date(1940, 1, 1) + timedelta(days=rng.randint(0, 365 * 60))
    visit = date(2026, 5, 1) + timedelta(days=rng.randint(0, 120))
    age = visit.year - dob.year - ((visit.month, visit.day) < (dob.month, dob.day))
    return {
        "layout": layout,
        "visit": visit.isoformat(),
        "truth": {
            "subject_id": f"SUBJ-{rng.randint(1, 9999):04d}",
            "age": str(age),
            "sex": sex or rng.choice(["Female", "Male"]),
            "date_of_birth": dob.isoformat(),
            "bp": f"{rng.randint(100, 165)}/{rng.randint(60, 100)}",
            "heart_rate": str(rng.randint(52, 110)),
            "haemoglobin": f"{rng.uniform(9.5, 17.5):.1f}",
            "wbc": f"{rng.uniform(3.0, 13.0):.1f}",
            "creatinine": str(rng.randint(45, 160)),
        },
        "labels": {
            "subject_id": rng.choice(["Subject ID", "Subject Number", "Participant ID"]),
            "sex": rng.choice(["Sex", "Gender"]),
            "dob": rng.choice(["Date of Birth", "DOB"]),
            "bp": rng.choice(["Blood Pressure", "BP"]),
            "hr": rng.choice(["Heart Rate", "Pulse", "HR"]),
            "hb": rng.choice(["Haemoglobin", "Hemoglobin", "Hb"]),
            "wbc": rng.choice(["White Blood Cell Count", "WBC", "White Cell Count"]),
            "cr": rng.choice(["Creatinine", "Serum Creatinine"]),
        },
    }


def render(case: dict, path: str) -> None:
    t, lb, v = case["truth"], case["labels"], case["visit"]
    c = canvas.Canvas(path, pagesize=A4)
    _, height = A4
    y = height - inch

    def line(text: str, dy: int = 17, font: str = "Helvetica", size: int = 10.5, x: float = inch) -> None:
        nonlocal y
        c.setFont(font, size)
        c.drawString(x, y, text)
        y -= dy

    line("CLINICAL REPORT (SYNTHETIC - FICTIONAL DATA)", font="Helvetica-Bold", size=13, dy=26)
    if case["layout"] == "prose":
        sex_word = "woman" if t["sex"] == "Female" else "man"
        text = (
            f"{lb['subject_id']} {t['subject_id']} is a {t['age']}-year-old {sex_word} ({lb['dob']} {t['date_of_birth']}) "
            f"seen on {v}. On examination {lb['bp']} was {t['bp']} mmHg and {lb['hr'].lower()} {t['heart_rate']} bpm. "
            f"Bloods drawn the same day showed {lb['hb']} {t['haemoglobin']} g/dL, {lb['wbc']} {t['wbc']} x10^9/L "
            f"and {lb['cr'].lower()} {t['creatinine']} umol/L. Plan: review in clinic in six weeks."
        )
        words, cur = text.split(), ""
        for w in words:  # naive wrap
            if len(cur) + len(w) > 95:
                line(cur)
                cur = ""
            cur += w + " "
        line(cur)
    else:
        line("Demographics", font="Helvetica-Bold", size=11.5)
        line(f"{lb['subject_id']}: {t['subject_id']}")
        line(f"Age: {t['age']}")
        line(f"{lb['sex']}: {t['sex']}")
        line(f"{lb['dob']}: {t['date_of_birth']}", dy=26)
        line("Vital Signs", font="Helvetica-Bold", size=11.5)
        line(f"{lb['bp']}: {t['bp']} mmHg  ({v})")
        line(f"{lb['hr']}: {t['heart_rate']} bpm  ({v})", dy=26)
        line("Laboratory Results", font="Helvetica-Bold", size=11.5)
        labs = [(lb["hb"], t["haemoglobin"], "g/dL", "12.0-17.5"), (lb["wbc"], t["wbc"], "x10^9/L", "4.0-11.0"),
                (lb["cr"], t["creatinine"], "umol/L", "45-110")]
        if case["layout"] == "table":
            cols = (inch, 3.2 * inch, 4.2 * inch, 5.3 * inch)
            for i, head in enumerate(("Test", "Result", "Units", "Reference")):
                c.setFont("Helvetica-Bold", 10)
                c.drawString(cols[i], y, head)
            y -= 17
            for row in labs:
                for i, cell in enumerate(row):
                    c.setFont("Helvetica", 10)
                    c.drawString(cols[i], y, cell)
                y -= 17
        else:
            for name, val, unit, ref in labs:
                line(f"{name}: {val} {unit}  (Ref {ref})  {v}")
    c.showPage()
    c.save()


# ---------------------------------------------------------------- scoring
def _num(s) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", str(s or ""))
    return float(m.group()) if m else None


def _first(items, pred):
    return next((x for x in items if pred(x)), None)


# Lab names that contain "hb"/"hemo" but are not haemoglobin.
_NOT_HB = ("a1c", "glyc", "mch")


def _iso(value) -> str | None:
    """Best-effort parse of a date in the formats reports use; None if it isn't a date."""
    from datetime import datetime

    v = str(value or "").strip()
    # DD/MM before MM/DD: the generators only write day-first dates (NZ convention).
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%Y/%m/%d", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def predicted(record, visit: str | None = None) -> dict:
    """Pick the value the system reports for each benchmark field.

    When several rows match (e.g. current and previous haemoglobin), prefer one dated on the visit date;
    otherwise take the first match, as a reviewer scanning the list would.
    """
    d = record.demographics
    vit = [(str(x.type.value or "").lower(), x.value.value, _iso(x.date.value)) for x in record.vitals]
    lab = [(str(x.test_name.value or "").lower(), x.value.value, _iso(x.date.value)) for x in record.labs]

    def pick(rows, keys, exclude=()):
        hits = [r for r in rows if any(k in r[0] for k in keys) and not any(e in r[0] for e in exclude)]
        dated = [r for r in hits if visit and r[2] == visit]
        hit = (dated or hits or [None])[0]
        return hit[1] if hit else None

    return {
        "subject_id": d.subject_id.value, "age": d.age.value, "sex": d.sex.value,
        "date_of_birth": d.date_of_birth.value,
        "bp": pick(vit, ("pressure", "bp", "systolic")), "heart_rate": pick(vit, ("heart", "pulse", "hr")),
        "haemoglobin": pick(lab, ("haemo", "hemo", "hb"), _NOT_HB), "wbc": pick(lab, ("white", "wbc", "leuk")),
        "creatinine": pick(lab, ("creat",)),
    }


def correct(field: str, truth, pred) -> bool:
    """truth: a string, a list of acceptable strings, or None (field absent: correct only if left empty)."""
    empty = pred is None or str(pred).strip() == "" or str(pred).strip().lower() in ("null", "none", "n/a")
    if truth is None:
        return empty
    if empty:
        return False
    if isinstance(truth, list):
        return any(correct(field, t, pred) for t in truth)
    p = str(pred).strip().lower()
    if field == "sex":
        return p[:1] == truth[:1].lower()
    if field == "subject_id":
        return p.upper() == truth.upper()
    if field == "date_of_birth":
        return _iso(p) == truth or re.sub(r"\D", "", p) == re.sub(r"\D", "", truth)
    if field == "bp":
        return re.sub(r"\s", "", p).startswith(truth)
    a, b = _num(p), _num(truth)
    return a is not None and abs(a - b) < 1e-6


# ---------------------------------------------------------------- run
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="")
    ap.add_argument("--min-accuracy", type=float, default=0.0,
                    help="exit 1 if overall field accuracy (0-1) is below this")
    ap.add_argument("--tier", choices=("easy", "hard"), default="easy")
    ap.add_argument("--model", default="", help="override ANTHROPIC_MODEL for this run")
    ap.add_argument("--effort", default="", help="override ANTHROPIC_EFFORT for this run")
    a = ap.parse_args()

    from app.config import get_settings
    from app.pipeline.classify import classify_document
    from app.pipeline.extract import extract_text
    from app.pipeline.llm import extract_clinical_record

    from app.pipeline.providers.router import ModelRouter, resolve_chain

    settings = get_settings()
    if a.model:
        settings.anthropic_model = a.model
        settings.llm_model = ""  # LLM_MODEL would otherwise win over --model in router.model_for
    if a.effort:
        settings.anthropic_effort = a.effort
    rng = random.Random(a.seed)
    layouts = LAYOUTS if a.tier == "easy" else synthetic_hard.VARIANTS
    # Sex alternates per layout cycle so every layout sees both (it drives "woman"/"man" in prose).
    sexes = [("Female", "Male")[(i // len(layouts)) % 2] for i in range(a.n)]
    if a.tier == "easy":
        cases = [make_case(rng, layouts[i % len(layouts)], sexes[i]) for i in range(a.n)]
    else:
        cases = [synthetic_hard.make_hard_case(rng, layouts[i % len(layouts)], sexes[i]) for i in range(a.n)]
    model_name = "stub" if settings.llm_stub else None
    calls: list = []
    router = None if settings.llm_stub else ModelRouter(resolve_chain(), on_attempt=calls.append)
    per_field = {f: [0, 0] for f in FIELDS}
    per_layout = {l: [0, 0] for l in layouts}
    rows, t0 = [], time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        for i, case in enumerate(cases):
            pdf = Path(tmp) / f"case{i}.pdf"
            if a.tier == "easy":
                render(case, str(pdf))
            else:
                synthetic_hard.render_hard(case, str(pdf), random.Random(a.seed * 1000 + i))
            text = extract_text(pdf.read_bytes()).full_text
            dtype = classify_document(text)
            try:
                record, model_name, _, _ = extract_clinical_record(text, str(getattr(dtype, "value", dtype)), router=router)
                pred = predicted(record, case["visit"])
                err = None
            except Exception as exc:  # one bad document shouldn't sink the run
                pred, err = {}, f"{type(exc).__name__}: {exc}"
            ok = {f: correct(f, case["truth"][f], pred.get(f)) for f in FIELDS}
            for f, good in ok.items():
                per_field[f][0] += good
                per_field[f][1] += 1
                per_layout[case["layout"]][0] += good
                per_layout[case["layout"]][1] += 1
            rows.append({"case": i, "layout": case["layout"], "labels": case["labels"], "truth": case["truth"],
                         "predicted": pred, "correct": ok, "error": err})

    pct = lambda c: f"{100 * c[0] / c[1]:5.1f}%" if c[1] else "  n/a"
    total = [sum(v[0] for v in per_field.values()), sum(v[1] for v in per_field.values())]
    answered = [c for c in calls if c.outcome == "success"]
    u = {"calls": len(answered), "input": sum(c.input_tokens or 0 for c in answered),
         "output": sum(c.output_tokens or 0 for c in answered)}
    known = answered and all(c.cost_usd is not None for c in answered)
    cost = f"${sum(c.cost_usd for c in answered):.2f}" if known else "n/a"
    print(f"model: {model_name}   effort: {settings.anthropic_effort}   tier: {a.tier}   documents: {a.n}   "
          f"seed: {a.seed}   {time.monotonic() - t0:.0f}s")
    print(f"API calls: {u['calls']}   tokens in {u['input']:,} / out {u['output']:,}   cost: {cost}")
    print(f"overall field accuracy: {pct(total)}  ({total[0]}/{total[1]})\n")
    print("by field:   " + "  ".join(f"{f} {pct(c)}" for f, c in per_field.items()))
    print("by layout:  " + "  ".join(f"{l} {pct(c)}" for l, c in per_layout.items()))
    errors = [r for r in rows if r["error"]]
    if errors:
        print(f"\n{len(errors)} document(s) raised: {errors[0]['error']}")
    if a.out:
        Path(a.out).write_text(json.dumps({"model": model_name, "effort": settings.anthropic_effort,
                                           "tier": a.tier, "usage": u, "cost": cost, "n": a.n, "seed": a.seed,
                                           "overall": total, "per_field": per_field, "per_layout": per_layout,
                                           "cases": rows}, indent=2), encoding="utf-8")
        print(f"details: {a.out}")
    accuracy = total[0] / total[1] if total[1] else 0.0
    if errors:
        print(f"FAIL: {len(errors)} document(s) raised")
        return 1
    if accuracy < a.min_accuracy:
        print(f"FAIL: accuracy {accuracy:.3f} below --min-accuracy {a.min_accuracy}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
