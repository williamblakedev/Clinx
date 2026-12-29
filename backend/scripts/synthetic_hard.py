"""Hard tier for scripts/synthetic_eval.py: the document shapes where extraction actually fails.

Variants (all fictional data):
- multipage    demographics on page 1, a page of narrative, results on page 3
- distractors  HbA1c / MCH / MCHC next to haemoglobin, plus an older "previous results" table
- units_dates  Hb in g/L, DOB as 14/03/1968 or 14 Mar 1968, sex as F/M, unusual labels
- missing      DOB and heart rate genuinely absent: the right answer is "nothing", not a guess
- scanned      image-only PDF (slight rotation, blur, noise), so text comes from OCR

Truth values are either a string, a list of acceptable strings (e.g. 132 g/L or 13.2 g/dL), or None
(the field is absent and must come back empty).
"""

from __future__ import annotations

import io
import random
from datetime import date, timedelta

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas

VARIANTS = ("multipage", "distractors", "units_dates", "missing", "scanned")

FILLER = (
    "History: presented with intermittent fatigue over three months. No chest pain. Medications reviewed and "
    "unchanged. Social: lives with partner, non-smoker, occasional alcohol. Family history of type 2 diabetes. "
    "Examination unremarkable apart from mild pallor. Discussed results and follow-up plan with the patient, "
    "who agreed to repeat bloods in six weeks and to return sooner if symptoms worsen."
)


def make_hard_case(rng: random.Random, variant: str, sex: str) -> dict:
    dob = date(1940, 1, 1) + timedelta(days=rng.randint(0, 365 * 60))
    visit = date(2026, 5, 1) + timedelta(days=rng.randint(0, 120))
    prev = visit - timedelta(days=rng.randint(150, 400))
    age = visit.year - dob.year - ((visit.month, visit.day) < (dob.month, dob.day))
    hb = round(rng.uniform(9.5, 17.5), 1)
    truth = {
        "subject_id": f"SUBJ-{rng.randint(1, 9999):04d}",
        "age": str(age),
        "sex": sex,
        "date_of_birth": dob.isoformat(),
        "bp": f"{rng.randint(100, 165)}/{rng.randint(60, 100)}",
        "heart_rate": str(rng.randint(52, 110)),
        "haemoglobin": f"{hb:.1f}",
        "wbc": f"{rng.uniform(3.0, 13.0):.1f}",
        "creatinine": str(rng.randint(45, 160)),
    }
    case = {"layout": variant, "visit": visit.isoformat(), "prev": prev.isoformat(), "truth": truth,
            "labels": {}, "extra": {
                "hba1c": f"{rng.uniform(5.0, 9.5):.1f}", "mch": f"{rng.uniform(26, 34):.1f}",
                "mchc": f"{rng.uniform(31, 36):.1f}",
                "prev_hb": f"{round(hb + rng.choice([-1.8, -1.2, 1.1, 1.6]), 1):.1f}",
                "prev_wbc": f"{rng.uniform(3.0, 13.0):.1f}", "prev_cr": str(rng.randint(45, 160)),
                "prev_bp": f"{rng.randint(100, 165)}/{rng.randint(60, 100)}",
                "dob_style": rng.choice(["%d/%m/%Y", "%d %b %Y"]),
            }}
    if variant == "units_dates":
        truth["haemoglobin"] = [str(int(round(hb * 10))), f"{hb:.1f}"]  # written in g/L; g/dL conversion OK
    if variant == "missing":
        truth["date_of_birth"] = None
        truth["heart_rate"] = None
    return case


def _page_writer(c, height):
    state = {"y": height - inch}

    def line(text, dy=17, font="Helvetica", size=10.5, x=inch):
        c.setFont(font, size)
        c.drawString(x, state["y"], text)
        state["y"] -= dy

    def wrap(text, width=95):
        cur = ""
        for w in text.split():
            if len(cur) + len(w) > width:
                line(cur)
                cur = ""
            cur += w + " "
        line(cur)

    def table(rows, cols=(inch, 3.2 * inch, 4.3 * inch, 5.4 * inch), bold_first=True):
        for r, row in enumerate(rows):
            for i, cell in enumerate(row):
                c.setFont("Helvetica-Bold" if (bold_first and r == 0) else "Helvetica", 10)
                c.drawString(cols[i], state["y"], cell)
            state["y"] -= 17

    return line, wrap, table, state


def _draw(case: dict, c, height) -> None:
    t, x, v, variant = case["truth"], case["extra"], case["visit"], case["layout"]
    line, wrap, table, state = _page_writer(c, height)
    hb_value = t["haemoglobin"][0] if isinstance(t["haemoglobin"], list) else t["haemoglobin"]
    hb_unit = "g/L" if variant == "units_dates" else "g/dL"
    sex_txt = t["sex"][0] if variant == "units_dates" else t["sex"]
    from datetime import date as _d
    dob_txt = (_d.fromisoformat(t["date_of_birth"]).strftime(x["dob_style"])
               if variant == "units_dates" else t["date_of_birth"])
    id_label = "Pt Ref" if variant == "units_dates" else "Subject ID"

    line("OUTPATIENT CLINIC LETTER (SYNTHETIC - FICTIONAL DATA)", font="Helvetica-Bold", size=13, dy=26)
    line(f"{id_label}: {t['subject_id']}")
    line(f"Age: {t['age']}    {'M/F' if variant == 'units_dates' else 'Sex'}: {sex_txt}")
    if t["date_of_birth"] is not None:
        line(f"DOB: {dob_txt}")
    line(f"Clinic date: {v}", dy=26)

    if variant == "multipage":
        for _ in range(2):
            wrap(FILLER)
        c.showPage()
        line, wrap, table, state = _page_writer(c, height)
        line("Clinical narrative (continued)", font="Helvetica-Bold", size=11.5)
        for _ in range(4):
            wrap(FILLER)
        c.showPage()
        line, wrap, table, state = _page_writer(c, height)

    line("Observations", font="Helvetica-Bold", size=11.5)
    line(f"BP {t['bp']} mmHg")
    if t["heart_rate"] is not None:
        line(f"Pulse {t['heart_rate']} bpm")
    else:
        line("Pulse not recorded at this visit")
    line("", dy=10)
    line("Current results", font="Helvetica-Bold", size=11.5)
    rows = [("Test", "Result", "Units", "Date")]
    if variant == "distractors":
        rows.append(("HbA1c", x["hba1c"], "%", v))
    rows.append(("Haemoglobin", hb_value, hb_unit, v))
    if variant == "distractors":
        rows += [("MCH", x["mch"], "pg", v), ("MCHC", x["mchc"], "g/dL", v)]
    rows += [("WBC", t["wbc"], "x10^9/L", v), ("Creatinine", t["creatinine"], "umol/L", v)]
    table(rows)
    if variant == "distractors":
        line("", dy=10)
        line(f"Previous results ({case['prev']}) for comparison", font="Helvetica-Bold", size=11.5)
        table([("Test", "Result", "Units", "Date"), ("Haemoglobin", x["prev_hb"], "g/dL", case["prev"]),
               ("WBC", x["prev_wbc"], "x10^9/L", case["prev"]), ("Creatinine", x["prev_cr"], "umol/L", case["prev"]),
               ("BP", x["prev_bp"], "mmHg", case["prev"])])
    c.showPage()


def render_hard(case: dict, path: str, rng: random.Random | None = None) -> None:
    if case["layout"] != "scanned":
        c = canvas.Canvas(path, pagesize=A4)
        _draw(case, c, A4[1])
        c.save()
        return
    # Scanned: draw normally, rasterise, degrade like a cheap scanner, then store as an image-only PDF.
    import fitz
    from PIL import Image, ImageFilter

    rng = rng or random.Random(0)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    _draw(case, c, A4[1])
    c.save()
    src = fitz.open(stream=buf.getvalue(), filetype="pdf")
    out = fitz.open()
    for page in src:
        pix = page.get_pixmap(matrix=fitz.Matrix(3, 3), colorspace=fitz.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        img = img.rotate(rng.uniform(-1.2, 1.2), expand=False, fillcolor=255).filter(ImageFilter.GaussianBlur(0.4))
        px = img.load()
        for _ in range(img.width * img.height // 1500):  # salt-and-pepper speckle
            px[rng.randrange(img.width), rng.randrange(img.height)] = rng.choice((0, 255))
        jpg = io.BytesIO()
        img.save(jpg, format="JPEG", quality=70)
        p = out.new_page(width=page.rect.width, height=page.rect.height)
        p.insert_image(p.rect, stream=jpg.getvalue())
    out.save(path)
