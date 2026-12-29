"""Results read from a scan skip review only when two readings and the decimals agree, and boxes point at the source."""

from __future__ import annotations

import shutil

import fitz
import pytest

from app.pipeline import extract as extract_mod
from app.pipeline.evidence import check_record
from app.pipeline.extract import ExtractionResult, PageText, Token, extract_text
from app.pipeline.review import scan_check
from app.pipeline.tables import Word
from app.schemas import ClinicalRecord
from scripts.synthetic_rows import make_case
from tests.conftest import PASSWORD
from tests.test_evidence import fv, lab

LINE = "Potassium | 4.7 | mmol/L | 3.5-5.2 | 01/02/2026"


def scan(line=LINE, *, conf=95.0, differ=(), beside=False, digital=False):
    """One scanned line, with a word per token. `differ` lists the words the second reading has otherwise."""
    tokens, at = [], 0
    for word in line.split(" "):
        if word != "|":
            tokens.append(Token(at, at + len(word), (at / 100, 0.1, (at + len(word)) / 100, 0.12),
                                None if digital else conf, word not in differ, beside))
        at += len(word) + 1
    result = ExtractionResult([PageText(1, line, "ocr", tokens)], 1)
    return result, result.full_text


def checked(line=LINE, value="4.7", ref="3.5-5.2", unit="mmol/L", date="2026-02-01", **kwargs):
    result, text = scan(line, **kwargs)
    row = {**lab(value, line, name="Potassium", unit=unit, date=None), "reference_range": fv(ref, line), "date": fv(date, "01/02/2026")}
    record = ClinicalRecord.model_validate({"labs": [row]})
    return check_record(record, text, scanned_pages={1}, scan_check=scan_check(result)).labs[0].value


def test_agreeing_scan_row_skips_review_and_says_why():
    value = checked()
    assert value.issues == [] and value.confidence > 0.7
    assert value.decision == {"version": "r2", "ocr_confidence": 95, "reads_agree": True, "decimals_match": True}


@pytest.mark.parametrize(("change", "issue"), [
    ({"differ": ("4.7",)}, "scan_reads_differ"),
    ({"differ": ("mmol/L",)}, "scan_reads_differ"),
    ({"differ": ("3.5-5.2",)}, "scan_reads_differ"),
    ({"beside": True}, "scan_reads_differ"),  # the second reading saw a word, such as "not", that the first missed
    ({"conf": 79.0}, "scan_unclear"),
    ({"line": LINE.replace("4.7", "47"), "value": "47"}, "scan_decimals"),  # both readings lost the point
    ({"line": LINE.replace("4.7", "47").replace("3.5-5.2", "3-5"), "value": "47", "ref": "3-5"}, "scan_decimals"),
    ({"line": LINE.replace(" | 3.5-5.2", ""), "ref": None}, "scan_no_range"),
    ({"line": LINE.replace("4.7", ">4.7"), "value": ">4.7"}, "scan_no_range"),
    ({"line": LINE.replace("4.7", "> 4.7"), "value": "4.7"}, "comparator_mismatch"),
    ({"line": LINE.replace("mmol/L", "x1049/L"), "unit": "x1049/L"}, "scan_incomplete"),
    ({"unit": None}, "scan_incomplete"),
    ({"date": None}, "scan_incomplete"),
    ({"line": LINE + " | wrong tube"}, "scan_extra_text"),
    ({"digital": True}, "scanned"),  # a page that mixes PDF text and OCR: nothing to compare
])
def test_scan_row_goes_to_review(change, issue):
    value = checked(**change)
    assert issue in value.issues and value.confidence < 0.7


def test_a_misread_field_is_flagged_as_well_as_the_result():
    result, text = scan(LINE.replace("5.2", "5.2."), differ=("3.5-5.2.",))
    line = LINE.replace("5.2", "5.2.")
    row = {**lab("4.7", line, name="Potassium", unit="mmol/L", date=None), "reference_range": fv("3.5-5.2.", line), "date": fv("2026-02-01", "01/02/2026")}
    out = check_record(ClinicalRecord.model_validate({"labs": [row]}), text, scanned_pages={1}, scan_check=scan_check(result)).labs[0]
    assert out.value.issues == ["scan_reads_differ"] and out.reference_range.issues == ["scan_unclear"]
    assert out.unit.issues == [] and "doubtful" not in out.value.decision


def test_patient_details_on_a_scan_always_go_to_review():
    result, text = scan("Age: 44 years")
    record = ClinicalRecord.model_validate({"demographics": {"age": fv("44", "Age: 44 years")}})
    out = check_record(record, text, scanned_pages={1}, scan_check=scan_check(result))
    assert out.demographics.age.issues == ["scanned"]


@pytest.mark.parametrize("variant", ["panel", "cumulative", "letter", "sideways", "discharge"])
def test_boxes_surround_the_words_they_claim(variant):
    """Read the words back from inside each box on the real page."""
    pdf, truth = make_case(variant, 3)
    result = extract_text(pdf)
    text, doc, found = result.full_text, fitz.open(stream=pdf, filetype="pdf"), 0
    for x in check_record(truth, text).labs:
        if not x.value.value_span:
            continue
        boxes = result.boxes(*x.value.value_span)
        assert boxes, x.value.value
        page = doc[boxes[0]["page"] - 1]
        inside = " ".join(page.get_textbox(fitz.Rect(b["x0"] * page.rect.width, b["y0"] * page.rect.height, b["x1"] * page.rect.width,
                                                     b["y1"] * page.rect.height)) for b in boxes)
        assert x.value.value in inside
        found += 1
    assert found >= 5


def test_a_tall_smudge_does_not_stretch_the_box():
    result, text = scan("Potassium 4.7 es mmol/L")
    result.pages[0].tokens[2].box = (0.15, 0.05, 0.17, 0.3)
    at = text.index("Potassium")
    assert [(b["y0"], b["y1"]) for b in result.boxes(at, len(text))] == [(0.1, 0.12)]


def test_a_result_is_never_marked_in_another_tests_row():
    """Found by review: a cell on a line of its own matched the first 140 on the page, in the blood pressure."""
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 60), "Blood pressure 140 / 90 mmHg, measured twice while sitting")
    for x, words in ((50, "Sodium"), (200, "140"), (300, "mmol/L")):
        page.insert_text((x, 110), words)
    result = extract_text(doc.tobytes())
    at = result.full_text.rindex("140")
    for box in result.boxes(at, at + 3):
        assert abs(box["y0"] * page.rect.height - 100) < 12


@pytest.mark.parametrize("tilt", [0.0, 0.03])
@pytest.mark.parametrize("word", ["haemolysed", "No", ">"])
def test_a_word_only_the_second_reading_saw(tilt, word):
    def at(x, y, text):
        return Word(x, y + tilt * x, x + 10 * len(text), y + 20 + tilt * x, text, conf=95.0)

    first = [(0, 3, at(500, 100, "4.7"))]
    bigger = [Word(1.5 * w.x0, 1.5 * w.y0, 1.5 * w.x1, 1.5 * w.y1, w.text) for w in (first[0][2], at(1300, 100, word))]
    assert extract_mod._compare(first, (1800, 2500), bigger, 1.5, tilt)[0].missed_beside


def test_comparators_survive_a_real_scan():
    """Found by review: OCR gives "> 1000" as two words, and dropping the ">" left a plain 1000 that skipped review."""
    if not shutil.which("tesseract"):
        pytest.skip("needs Tesseract")
    doc = fitz.open()
    page = doc.new_page()
    for n, row in enumerate([("Test", "Result", "Units", "Reference"), ("Ferritin", "> 1000", "ug/L", "30-400"), ("Lipase", "> 300", "U/L", "13-60"),
                             ("Sodium", "140", "mmol/L", "135-145"), ("Urea", "5.1", "mmol/L", "2.5-7.8")]):
        for x, words in zip((60, 200, 300, 420), row):
            page.insert_text((x, 100 + 20 * n), words, fontsize=11)
    image = fitz.open()
    image.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, stream=page.get_pixmap(dpi=200).tobytes("png"))
    text = extract_text(image.tobytes()).full_text
    assert "> 1000" in text and "> 300" in text


def test_boxes_follow_a_rotated_page():
    doc = fitz.open()
    page = doc.new_page(width=400, height=600)
    page.insert_text((50, 100), "Sodium 140 mmol/L, a line long enough to count as text on this page")
    page.set_rotation(90)
    result = extract_text(doc.tobytes())
    at = result.full_text.index("140")
    box = result.boxes(at, at + 3)[0]
    # Turned 90 degrees clockwise, the top left of the page is at the top right.
    assert box["x0"] > 0.75 and box["y0"] < 0.35


def test_second_reading_runs_on_a_real_scan():
    if not shutil.which("tesseract"):
        pytest.skip("needs Tesseract")
    result = extract_text(make_case("scanned", 1)[0])
    tokens = result.pages[0].tokens
    assert sum(t.agreed for t in tokens) > 0.5 * len(tokens) and all(t.conf is not None for t in tokens)
    text = result.full_text
    first = result.page_char_offsets[1][0]
    for t in tokens:
        assert " " not in text[first + t.start:first + t.end]


def test_second_reading_can_be_switched_off(monkeypatch):
    if not shutil.which("tesseract"):
        pytest.skip("needs Tesseract")
    monkeypatch.setattr(extract_mod.settings, "ocr_second_read", False)
    assert not any(t.agreed for t in extract_text(make_case("scanned", 1)[0]).pages[0].tokens)


# --- Through the API ---


@pytest.fixture(scope="module")
def reviewed(api, tmp_path_factory):
    from app import tasks
    from scripts import make_sample_pdf

    r = api.post("/auth/login", json={"email": "admin@clinx.test", "password": PASSWORD})
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    path = tmp_path_factory.mktemp("pdf") / "sample.pdf"
    make_sample_pdf.build(str(path))
    doc = api.post("/documents", headers=headers, files={"file": ("s.pdf", path.read_bytes(), "application/pdf")}).json()
    tasks._run_pipeline(doc["id"])
    return headers, api.get(f"/documents/{doc['id']}", headers=headers).json()


def test_fields_carry_boxes_and_a_decision(reviewed):
    _, doc = reviewed
    placed = [f for f in doc["fields"] if f["boxes"]]
    assert len(placed) > 5
    for f in placed:
        assert all(0 <= b["x0"] < b["x1"] <= 1 and 0 <= b["y0"] < b["y1"] <= 1 for b in f["boxes"])
    assert all(f["decision"]["skips_review"] is not f["review_required"] for f in doc["fields"])


def test_page_images(api, reviewed):
    headers, doc = reviewed
    r = api.get(f"/documents/{doc['id']}/pages/1", headers=headers)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    for page in (0, 99):
        assert api.get(f"/documents/{doc['id']}/pages/{page}", headers=headers).status_code == 404
    assert api.get(f"/documents/{doc['id']}/pages/1").status_code == 401


def test_a_file_that_is_not_a_pdf_has_no_pages(api, reviewed):
    headers, _ = reviewed
    doc = api.post("/documents", headers=headers, files={"file": ("x.pdf", b"not a pdf", "application/pdf")}).json()
    assert api.get(f"/documents/{doc['id']}/pages/1", headers=headers).status_code == 422


def test_the_rest_of_a_row_that_lost_its_value_is_still_checked():
    """A reviewer completes this row by typing the number, so its misread unit has to be flagged as well."""
    line = "Potassium | x1049/L | 3.5-5.2 | 01/02/2026"
    result, text = scan(line, differ=("3.5-5.2",))
    row = {**lab(None, None, name="Potassium", unit="x1049/L", date=None), "reference_range": fv("3.5-5.2", line), "date": fv("2026-02-01", "01/02/2026")}
    row["test_name"], row["unit"] = fv("Potassium", line), fv("x1049/L", line)
    record = ClinicalRecord.model_validate({"labs": [row]})
    out = check_record(record, text, scanned_pages={1}, scan_check=scan_check(result)).labs[0]
    assert out.value.issues == ["no_value"] and out.test_name.issues == []
    assert "scan_unclear" in out.unit.issues and "scan_unclear" in out.reference_range.issues
