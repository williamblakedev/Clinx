"""Tables keep their empty cells, and the column decides which date a result belongs to."""

from __future__ import annotations

import pytest

from app.pipeline.extract import extract_text
from app.pipeline.tables import Word, find_tables, group_lines, page_text
from scripts.synthetic_rows import make_case
from tests.test_evidence import assert_trusted, extract, fv, lab  # noqa: F401


def words(*rows, tilt=0.0):
    """Each row is {x: text}; a word is 5 points a letter and 9 high, lines are 14 apart."""
    out = []
    for n, row in enumerate(rows):
        for x, text in row.items():
            for part in text.split():
                y = 14 * n + tilt * x
                out.append(Word(x, y, x + 5 * len(part), y + 9, part, line=n))
                x += 5 * len(part) + 3
    return out


GRID = ({0: "Test", 100: "01/01/2026", 200: "01/02/2026", 300: "Units"}, {0: "Sodium", 100: "138", 200: "141", 300: "mmol/L"},
        {0: "Free T4", 200: "14.2", 300: "pmol/L"}, {0: "Urea", 100: "5.1", 300: "mmol/L"})


@pytest.mark.parametrize("tilt", [0.0, 0.02, -0.02])
def test_empty_cells_are_kept(tilt):
    lines = page_text(words(*GRID, tilt=tilt), tilted=True).strip().split("\n")
    assert lines == ["Test | 01/01/2026 | 01/02/2026 | Units", "Sodium | 138 | 141 | mmol/L",
                     "Free T4 |  | 14.2 | pmol/L", "Urea | 5.1 |  | mmol/L"]


def test_prose_and_label_pairs_are_not_tables():
    rows = ({0: "The patient was seen today and is well"}, {0: "Name: A", 200: "DOB: 01/01/1960"}, {0: "Ward: 4", 200: "Bed: 2"})
    assert find_tables(group_lines(words(*rows))) == []


def test_heading_inside_a_table_does_not_break_the_columns():
    rows = (*GRID[:2], {0: "BIOCHEMISTRY"}, *GRID[2:])
    assert page_text(words(*rows)).split("\n")[2:4] == ["BIOCHEMISTRY", "Free T4 |  | 14.2 | pmol/L"]


@pytest.mark.parametrize("variant", ["cumulative", "transposed", "scanned"])
def test_real_pdfs_keep_every_row_the_same_width(variant):
    text = extract_text(make_case(variant, 1)[0]).full_text
    rows = [line for line in text.split("\n") if "|" in line]
    assert len(rows) > 5 and len({line.count("|") for line in rows}) == 1


TABLE = "--- Page 1 ---\nTest | 01/01/2026 | 01/02/2026 | 01/03/2026 | Units\nHaemoglobin | 110 |  | 130 | g/L\nUrea |  | 5.1 |  | mmol/L\n"


def cell(value, date, name="Haemoglobin", quote="Haemoglobin | 110 |  | 130 | g/L", unit="g/L"):
    shown = f"{date[8:]}/{date[5:7]}/{date[:4]}" if date else None
    return {**lab(value, quote, name=name, unit=unit, date=None), "date": fv(date, shown)}


@pytest.mark.parametrize(("value", "date", "ok"), [
    ("110", "2026-01-01", True), ("130", "2026-03-01", True), ("110", "2026-02-01", False), ("130", "2026-02-01", False),
    ("130", "2026-01-01", False),
])
def test_column_settles_the_date(extract, value, date, ok):  # noqa: F811
    out = extract(text=TABLE, labs=[cell(value, date)])
    if ok:
        for field in out.values():
            assert_trusted(field)
    else:
        assert "other_date" in out["labs[0].date"].issues


def test_missing_date_is_flagged_when_the_report_has_dates(extract):  # noqa: F811
    assert "no_date" in extract(text=TABLE, labs=[cell("110", None)])["labs[0].value"].issues
    undated = "--- Page 1 ---\nDOB: 14/03/1968\nHaemoglobin 110 g/L\n"
    assert_trusted(extract(text=undated, labs=[cell("110", None, quote="Haemoglobin 110 g/L")])["labs[0].value"])


def test_result_under_a_previous_column_is_in_doubt(extract):  # noqa: F811
    text = "--- Page 1 ---\nTest | Previous | Result | Units\nSodium | 131 | 140 | mmol/L\nPotassium | 4.1 |  | mmol/L\n"
    row = lab("4.1", "Potassium | 4.1 |  | mmol/L", name="Potassium", unit="mmol/L", date=None)
    assert "in_doubt" in extract(text=text, labs=[row])["labs[0].value"].issues


SIDEWAYS = ("--- Page 1 ---\nDate | Haemoglobin | Sodium | Potassium\n | g/L | mmol/L | mmol/L\n01/01/2026 | 110 | 138 | 4.1\n"
            "01/02/2026 |  | 141 | 4.4\n")


@pytest.mark.parametrize(("name", "value", "unit", "date", "quote", "ok"), [
    ("Haemoglobin", "110", "g/L", "2026-01-01", "01/01/2026 | 110 | 138 | 4.1", True),
    ("Potassium", "4.4", "mmol/L", "2026-02-01", "01/02/2026 |  | 141 | 4.4", True),
    ("Haemoglobin", "141", "g/L", "2026-02-01", "01/02/2026 |  | 141 | 4.4", False),
    ("Sodium", "4.4", "mmol/L", "2026-02-01", "01/02/2026 |  | 141 | 4.4", False),
    ("Sodium", "138", "mmol/L", "2026-02-01", "01/01/2026 | 110 | 138 | 4.1", False),
])
def test_table_with_tests_across_the_top(extract, name, value, unit, date, quote, ok):  # noqa: F811
    row = {**cell(value, date, name=name, quote=quote, unit=unit), "test_name": fv(name, "Date | Haemoglobin | Sodium | Potassium"),
           "unit": fv(unit, "| g/L | mmol/L | mmol/L")}
    out = extract(text=SIDEWAYS, labs=[row])
    if ok:
        for field in out.values():
            assert_trusted(field)
    else:
        assert out["labs[0].value"].review_required or out["labs[0].date"].review_required


# --- Found by review: tables that look right and aren't ---


def tilted(rows, degrees):
    import math

    from app.pipeline.tables import page_text as render

    slope = math.tan(math.radians(degrees))
    out = []
    for n, w in enumerate(words(*rows)):
        out.append(Word(w.x0, w.y0 + slope * w.x0, w.x1, w.y1 + slope * w.x0, w.text, line=int(w.y0 // 14)))
    return render(out, tilted=True)


WIDE = [{0: "Test name", 380: "Result", 460: "Units"}, *({0: f"{n} level", 380: v, 460: "mmol/L"} for n, v in
        (("Sodium", "138"), ("Potassium", "4.1"), ("Urea", "5.5"), ("Chloride", "101"), ("Calcium", "2.31"), ("Lactate", "1.2")))]


@pytest.mark.parametrize("degrees", [-9, -5, -4, -3, -1, 0, 1, 3, 4, 5, 9])
def test_tilted_scan_never_pairs_a_name_with_another_rows_value(degrees):
    for line in tilted(WIDE, degrees).split("\n"):
        for name, value in (("Sodium", "138"), ("Potassium", "4.1"), ("Urea", "5.5"), ("Lactate", "1.2")):
            others = {"138", "4.1", "5.5", "101", "2.31", "1.2"} - {value}
            assert name not in line or not others & set(line.replace("|", " ").split()), line


def grid(text, *rows, extract):  # noqa: F811
    return extract(text=f"--- Page 1 ---\n{text}\n", labs=[
        {**lab(v, q, name=n, unit=None, date=None), "test_name": fv(n, h), "date": fv(d, f"{d[8:]}/{d[5:7]}/{d[:4]}")} for n, v, q, h, d in rows])


def test_two_dates_in_one_heading_cell_are_uncertain(extract):  # noqa: F811
    text = "Test | 01/01/2026 01/02/2026 | Units\nUrea | 5.1 | mmol/L"
    for day in ("2026-01-01", "2026-02-01"):
        out = grid(text, ("Urea", "5.1", "Urea | 5.1 | mmol/L", "Urea | 5.1", day), extract=extract)
        assert out["labs[0].date"].issues == ["unclear_date"]


def test_rows_that_cannot_be_aligned_are_not_written_as_a_table():
    rows = ({0: "Test", 100: "01/01/2026", 200: "01/02/2026", 300: "Units"}, {0: "Urea", 200: "5.1", 300: "mmol/L", 380: "2.5-7.8"},
            {0: "A very long test name that runs on", 200: "7", 300: "g/L"}, {0: "Sodium", 100: "138", 200: "141", 300: "mmol/L"})
    assert "|" not in page_text(words(*rows))


STACKED = ("Date | Haemoglobin | Platelets\n01/02/2026 | 128 | 250\nDate | Ferritin | B12\n01/02/2026 | 36 | 190")


@pytest.mark.parametrize(("name", "value", "head", "ok"), [
    ("Ferritin", "36", "Date | Ferritin | B12", True), ("Haemoglobin", "36", "Date | Haemoglobin | Platelets", False),
    ("Platelets", "190", "Date | Haemoglobin | Platelets", False),
])
def test_second_table_does_not_use_the_first_tables_headings(extract, name, value, head, ok):  # noqa: F811
    out = grid(STACKED, (name, value, "01/02/2026 | 36 | 190", head, "2026-02-01"), extract=extract)
    assert out["labs[0].value"].review_required is not ok


def test_undated_table_does_not_take_a_date_from_the_table_above(extract):  # noqa: F811
    text = ("Test | 01/01/2026 | 01/02/2026 | Units\nSodium | 138 | 141 | mmol/L\nTest | Result | Range | Units\n"
            "Protein | 0.3 | 0-0.2 | g/L")
    out = grid(text, ("Protein", "0.3", "Protein | 0.3 | 0-0.2 | g/L", "Protein", "2026-01-01"), extract=extract)
    assert out["labs[0].date"].review_required


def test_date_above_the_headings_is_not_the_columns_date(extract):  # noqa: F811
    text = "Dr Lee | 05/03/2026 | Ward 4 |\nTest | Result | Range | Units\nUrea | 5.1 | 2.5-7.8 | mmol/L\nCollected: 01/02/2026"
    out = grid(text, ("Urea", "5.1", "Urea | 5.1 | 2.5-7.8 | mmol/L", "Urea", "2026-03-05"), extract=extract)
    assert out["labs[0].date"].review_required


@pytest.mark.parametrize(("name", "value", "ok"), [("Sodium", "138", True), ("Urea", "5.1", False)])
def test_blank_date_cell_does_not_take_the_date_above(extract, name, value, ok):  # noqa: F811
    text = "Test | Result | Units | Collected\nSodium | 138 | mmol/L | 01/01/2026\nUrea | 5.1 | mmol/L | "
    out = grid(text, (name, value, f"{name} | {value} | mmol/L", name, "2026-01-01"), extract=extract)
    assert out["labs[0].date"].review_required is not ok


@pytest.mark.parametrize("heading", ["Previous", "Prev", "Baseline", "Last", "Old", "Historic"])
def test_result_under_a_heading_that_means_old(extract, heading):  # noqa: F811
    text = f"Collected: 01/02/2026\nTest | {heading} | Result | Units\nUrea | 5.1 |  | mmol/L\nSodium | 138 | 141 | mmol/L"
    out = grid(text, ("Urea", "5.1", "Urea | 5.1 |  | mmol/L", "Urea", "2026-02-01"), extract=extract)
    assert "in_doubt" in out["labs[0].value"].issues


def test_results_read_from_a_scan_always_go_to_review():
    from app.pipeline.evidence import check_record
    from app.schemas import ClinicalRecord

    text = "--- Page 1 ---\nUrea 5.1 mmol/L\n--- Page 2 ---\nSodium 140 mmol/L"
    record = ClinicalRecord.model_validate({"labs": [
        lab("5.1", "Urea 5.1 mmol/L", name="Urea", unit="mmol/L", date=None), lab("140", "Sodium 140 mmol/L", name="Sodium", unit="mmol/L", date=None)]})
    urea, sodium = check_record(record, text, scanned_pages={2}).labs
    assert urea.value.issues == [] and sodium.value.issues == ["scanned"]


def test_large_tables_stay_fast():
    import time

    from app.pipeline.evidence import check_record
    from app.schemas import ClinicalRecord

    text = "Test | Result | Units\n" + "\n".join(f"Analyte{i} | {i}.5 | g/L" for i in range(5000))
    rows = [lab(f"{i}.5", f"Analyte{i} | {i}.5 | g/L", name=f"Analyte{i}", unit="g/L", date=None) for i in range(200)]
    started = time.perf_counter()
    check_record(ClinicalRecord.model_validate({"labs": rows}), text)
    assert time.perf_counter() - started < 15


@pytest.mark.parametrize("degrees", [-9, -6, -4, -2, 2, 4, 6, 9])
def test_real_ocr_of_a_tilted_page_never_moves_a_value(degrees):
    """The whole path with Tesseract: a wide gap between names and values is where rows used to be mixed up."""
    import io
    import re
    import shutil

    import fitz
    from PIL import Image

    if not shutil.which("tesseract"):
        pytest.skip("needs Tesseract")
    rows = [("Sodium", "138"), ("Potassium", "417"), ("Urea", "552"), ("Chloride", "101"), ("Calcium", "231"), ("Lactate", "126")]
    page = fitz.open().new_page(width=595, height=842)
    page.insert_text((56, 60), "NORTHSHORE HOSPITAL FICTIONAL PATIENT RESULTS")
    for n, (name, value) in enumerate([("Test", "Result"), *rows]):
        page.insert_text((56, 100 + 14 * n), name, fontsize=10)
        page.insert_text((430, 100 + 14 * n), value, fontsize=10)
        page.insert_text((490, 100 + 14 * n), "Units" if n == 0 else "units", fontsize=10)
    pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5))
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).rotate(degrees, expand=True, fillcolor="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    out = fitz.open()
    out.new_page(width=image.width / 2.5, height=image.height / 2.5).insert_image(
        fitz.Rect(0, 0, image.width / 2.5, image.height / 2.5), stream=buffer.getvalue())
    for line in extract_text(out.tobytes()).full_text.split("\n"):
        for name, value in rows:
            assert name not in line or not set(re.findall(r"\d+", line)) & {v for _, v in rows if v != value}, line


# --- Second table review ---


def trusted(out):
    return not any(f.review_required for k, f in out.items() if k.startswith("labs[0]."))


@pytest.mark.parametrize("corner", ["", "Visit", "Taken on"])
@pytest.mark.parametrize("second", ["Ferritin | Folate", "Ferritin | B12"])
def test_second_heading_row_is_recognised_without_a_known_first_cell(extract, corner, second):  # noqa: F811
    text = f"{corner} | Haemoglobin | Platelets\n01/02/2026 | 128 | 250\n{corner} | {second}\n01/02/2026 | 36 | 190"
    head = f"{corner} | Haemoglobin | Platelets"
    assert not trusted(grid(text, ("Haemoglobin", "36", "01/02/2026 | 36 | 190", head, "2026-02-01"), extract=extract))
    assert trusted(grid(text, ("Haemoglobin", "128", "01/02/2026 | 128 | 250", head, "2026-02-01"), extract=extract))
    assert trusted(grid(text, ("Ferritin", "36", "01/02/2026 | 36 | 190", f"{corner} | {second}", "2026-02-01"), extract=extract))


@pytest.mark.parametrize("header", [" | Result | Range | Units", "Urine tests | Result (g/L) | Limit | Lab"])
def test_undated_table_under_other_headings(extract, header):  # noqa: F811
    text = f"Test | 01/01/2026 | 01/02/2026 | Units\nSodium | 138 | 141 | mmol/L\n{header}\nProtein | 0.3 | 0-0.2 | A"
    assert not trusted(grid(text, ("Protein", "0.3", "Protein | 0.3 | 0-0.2 | A", "Protein", "2026-01-01"), extract=extract))


@pytest.mark.parametrize("text", [
    "Test | Specimen | 01/01/2026 | 01/02/2026\nSodium | Urine | 40 | 55",
    "Test | 01/01/2026 | 01/02/2026 | Units\nPotassium | 4.1 | 4.2 | mmol/L\nURINE\nSodium | 40 | 55 | mmol/L",
    "URINE\nTest | 01/01/2026 | 01/02/2026 | Units\nSodium | 40 | 55 | mmol/L",
])
def test_specimen_is_part_of_what_was_measured(extract, text):  # noqa: F811
    line = text.split("\n")[-1]
    assert not trusted(grid(text, ("Sodium", "40", line, "Sodium", "2026-01-01"), extract=extract))
    serum = text.replace("Urine", "Serum").replace("URINE", "SERUM")
    assert trusted(grid(serum, ("Sodium", "40", line.replace("Urine", "Serum"), "Sodium", "2026-01-01"), extract=extract))


@pytest.mark.parametrize(("above", "below", "ok"), [("Conjugated", "", False), ("", "(conjugated)", False), ("LIVER", "", True), ("Liver function", "", True)])
def test_wrapped_test_name(extract, above, below, ok):  # noqa: F811
    lines = ["Test | 01/01/2026 | 01/02/2026 | Units", "Urea | 5.1 | 5.2 | mmol/L", above, "Bilirubin | 12 |  | umol/L", below]
    text = "\n".join(x for x in lines if x)
    assert trusted(grid(text, ("Bilirubin", "12", "Bilirubin | 12 |  | umol/L", "Bilirubin", "2026-01-01"), extract=extract)) is ok


@pytest.mark.parametrize(("heading", "ok"), [
    ("Pre-op", False), ("Admission", False), ("2025", False), ("Control", False), ("Mean", False), ("Change", False), ("Target", False),
    ("Result", True), ("Value", True), ("Latest", True), ("Today", True), ("Result (umol/L)", True), ("Current result", True), ("", True),
])
def test_only_a_column_for_the_current_result_is_trusted(extract, heading, ok):  # noqa: F811
    text = f"Collected: 01/02/2026\nTest | {heading} | Comment | Units\nCreatinine | 88 |  | umol/L\nUrea | 5.1 |  | mmol/L"
    assert trusted(grid(text, ("Creatinine", "88", "Creatinine | 88 |  | umol/L", "Creatinine", "2026-02-01"), extract=extract)) is ok


@pytest.mark.parametrize(("date", "ok"), [("2026-02-01", True), ("2026-02-04", False)])
def test_reported_row_does_not_replace_the_collected_row(extract, date, ok):  # noqa: F811
    text = "Collected | 01/01/2026 | 01/02/2026\nReported | 03/01/2026 | 04/02/2026\nUrea | 5.1 | 5.9"
    assert trusted(grid(text, ("Urea", "5.9", "Urea | 5.1 | 5.9", "Urea", date), extract=extract)) is ok


@pytest.mark.parametrize("order", [("Collected", "Reported"), ("Reported", "Collected")])
@pytest.mark.parametrize(("date", "ok"), [("2026-02-01", True), ("2026-02-04", False)])
def test_reported_column_is_not_the_collection_date(extract, order, date, ok):  # noqa: F811
    shown = {"Collected": "01/02/2026", "Reported": "04/02/2026"}
    text = f"Test | Result | {order[0]} | {order[1]}\nUrea | 5.1 | {shown[order[0]]} | {shown[order[1]]}"
    assert trusted(grid(text, ("Urea", "5.1", "Urea | 5.1", "Urea", date), extract=extract)) is ok
