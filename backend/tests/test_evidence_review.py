"""Cases an independent review found: wrong values that looked trustworthy, and right ones that were blocked."""

from __future__ import annotations

import time

import pytest

from app.pipeline.evidence import check_record, find_dates
from app.schemas import ClinicalRecord
from tests.test_evidence import assert_blocked, assert_trusted, extract, fv, lab  # noqa: F401


def one(extract, text, value, quote=None, *, name, unit=None):  # noqa: F811
    quote = quote or text
    out = extract(text=f"--- Page 1 ---\n{text}\n", labs=[lab(value, quote, name=name, unit=unit, date=None)])
    return out["labs[0].value"], out


@pytest.mark.parametrize(("text", "name", "value"), [
    # a row the model did not also report
    ("Albumin 40 g/L\nUrea 14.2 mmol/L", "Albumin", "14.2"),
    ("Hep B antigen Not detected\nInfluenza PCR Detected", "Hep B antigen", "Detected"),
    # limits and targets
    ("CRP 48 mg/L <5.0", "CRP", "<5.0"), ("Sodium 128 mmol/L 135 to 145", "Sodium", "145"),
    ("CRP 48 mg/L 0 to 5", "CRP", "5"), ("HbA1c 61 mmol/mol (target 53)", "HbA1c", "53"),
    ("HbA1c target 53 mmol/mol", "HbA1c", "53"),
    # comparators and negation in words
    ("Troponin T less than 0.01 ug/L", "Troponin T", "0.01"), ("Parasites: None detected", "Parasites", "Detected"),
    ("COVID PCR detected: No", "COVID PCR", "Detected"),
    # results that no longer stand
    ("Potassium 6.1 mmol/L CANCELLED - haemolysed", "Potassium", "6.1"),
    ("Potassium was 4.1 last month and is 5.9 today", "Potassium", "4.1"),
    ("Potassium was 4.1 last month and is 5.9 today", "Potassium", "5.9"),
    ("Creatinine 13·2 mg/L", "Creatinine", "13"),
])
def test_wrong_or_doubtful_value_needs_a_reviewer(extract, text, name, value):  # noqa: F811
    field, _ = one(extract, text, value, name=name)
    assert field.review_required and field.issues


def test_unit_from_an_unreported_row_needs_a_reviewer(extract):  # noqa: F811
    text = "Albumin 40 g/L\nUrea 14.2 mmol/L"
    row = {**lab("40", "Albumin 40 g/L", name="Albumin", date=None), "unit": fv("mmol/L", "Urea 14.2 mmol/L")}
    out = extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])
    assert_trusted(out["labs[0].value"])
    assert out["labs[0].unit"].review_required


@pytest.mark.parametrize(("text", "name", "value"), [
    ("Fasting glucose 5.1 mmol/L", "AST", "5.1"), ("Free T4 14 pmol/L", "T4", "14"),
    ("Urine sodium 40 mmol/L", "Sodium", "40"), ("Lymphocytes % 21", "Lymphocytes", "21"),
])
def test_name_that_is_not_quite_the_test_needs_a_reviewer(extract, text, name, value):  # noqa: F811
    _, out = one(extract, text, value, name=name)
    assert out["labs[0].test_name"].review_required


@pytest.mark.parametrize(("text", "name", "value", "unit"), [
    ("BMI 27.1 kg/m²", "BMI", "27.1", "kg/m²"), ("eGFR 61 mL/min/1.73m²", "eGFR", "61", "mL/min/1.73m2"),
    ("WBC 5.1 x10E9/L", "WBC", "5.1", "x10^9/L"), ("CRP 3 <5 mg/L", "CRP", "3", "mg/L"),
    ("Troponin T less than 0.01 ug/L", "Troponin T", "<0.01", "ug/L"), ("Creatinine 13·2 mg/L", "Creatinine", "13.2", "mg/L"),
    ("Parasites: None detected", "Parasites", "None detected", None), ("Haemoglobin was 132 g/L", "Haemoglobin", "132", "g/L"),
    ("Potassium (serum) 4.1 mmol/L", "Potassium", "4.1", "mmol/L"),
])
def test_right_value_is_trusted(extract, text, name, value, unit):  # noqa: F811
    _, out = one(extract, text, value, name=name, unit=unit)
    for field in out.values():
        assert_trusted(field)


def test_pressure_may_be_split_but_not_swapped(extract):  # noqa: F811
    text, quote = "--- Page 1 ---\nBP 138/86 mmHg\n", "BP 138/86 mmHg"

    def pressures(systolic, diastolic):
        row = lambda n, v: {"type": fv(n, quote), "value": fv(v, quote), "unit": fv("mmHg", quote), "date": fv(None)}  # noqa: E731
        return extract(text=text, vitals=[row("Systolic", systolic), row("Diastolic", diastolic)])

    for field in pressures("138", "86").values():
        assert_trusted(field)
    swapped = pressures("86", "138")
    assert swapped["vitals[0].value"].review_required and swapped["vitals[1].value"].review_required
    whole = {"type": fv("Blood pressure", quote), "value": fv("138", quote), "unit": fv(None), "date": fv(None)}
    assert_blocked(extract(text=text, vitals=[whole])["vitals[0].value"], "value_not_in_quote")


# --- Patient details ---


def demo(extract, text, **details):  # noqa: F811
    out = extract(text=f"--- Page 1 ---\n{text}\n", demographics=details)
    return {k.split(".")[1]: f for k, f in out.items()}


def test_another_persons_details_never_replace_the_patients(extract):  # noqa: F811
    text = "Age 57 Sex M. Carer is a 72-year-old woman."
    out = demo(extract, text, age=fv("57", "Age 57", confidence=0.8), sex=fv("Male", "Sex M", confidence=0.8))
    assert (out["age"].value, out["sex"].value) == ("57", "Male")
    filled = demo(extract, "His 72-year-old woman carer attended")
    assert all(f.review_required for f in filled.values())


@pytest.mark.parametrize(("text", "field", "value"), [
    ("Temp 98.6 F", "sex", "Female"), ("History of MS", "sex", "Female"), ("Room 57", "age", "57"),
    ("Order number: 99213", "subject_id", "99213"), ("DOB: 14-03-68", "date_of_birth", "2068-03-14"),
])
def test_detail_that_only_looks_right_needs_a_reviewer(extract, text, field, value):  # noqa: F811
    assert demo(extract, text, **{field: fv(value, text)})[field].review_required


@pytest.mark.parametrize(("text", "field", "value"), [
    ("Sex: F", "sex", "Female"), ("M/F: F", "sex", "Female"), ("Gender: Male", "sex", "M"), ("57 yo M", "sex", "Male"),
    ("Age: 57 years", "age", "57"), ("a 57-year-old man", "age", "57"), ("MRN 99213", "subject_id", "99213"),
    ("Hospital number: ZZ12", "subject_id", "ZZ12"), ("DOB: 06/15/1968", "date_of_birth", "1968-06-15"),
    ("Born 14 March 1968", "date_of_birth", "1968-03-14"),
])
def test_labelled_detail_is_trusted(extract, text, field, value):  # noqa: F811
    assert_trusted(demo(extract, text, **{field: fv(value, text)})[field])


def test_two_digit_year_reads_as_the_most_recent_past(extract):  # noqa: F811
    text = "WBC 5.1 on 01/06/25"
    dated = lambda d: extract(text=f"--- Page 1 ---\n{text}\n", labs=[  # noqa: E731
        {**lab("5.1", "WBC 5.1", name="WBC", unit=None, date=None), "date": fv(d, "01/06/25")}])["labs[0].date"]
    assert_trusted(dated("2025-06-01"))
    assert dated("1925-06-01").review_required


# --- Rows kept ---


def test_timed_samples_are_separate_labs(extract):  # noqa: F811
    text = "--- Page 1 ---\nGlucose 1 hr 7.2 mmol/L\nGlucose 2 hr 7.2 mmol/L\n"
    rows = [lab("7.2", f"{n} 7.2 mmol/L", name=n, unit="mmol/L", date=None) for n in ("Glucose 1 hr", "Glucose 2 hr")]
    out = extract(text=text, labs=rows)
    assert {out["labs[0].test_name"].value, out["labs[1].test_name"].value} == {"Glucose 1 hr", "Glucose 2 hr"}


@pytest.mark.parametrize("quotes", [("Troponin 12 ng/L 08:00", "Troponin 12 ng/L 12:00"), ("Troponin 12 ng/L",) * 2])
def test_same_result_at_two_times_is_two_rows(extract, quotes):  # noqa: F811
    text = "--- Page 1 ---\nTroponin 12 ng/L 08:00\nTroponin 12 ng/L 12:00\n"
    out = extract(text=text, labs=[lab("12", q, name="Troponin", unit="ng/L", date=None) for q in quotes])
    assert "labs[1].value" in out


def test_same_place_quoted_twice_is_one_row(extract):  # noqa: F811
    text = "--- Page 1 ---\nTroponin 12 ng/L\n"
    rows = [lab("12", q, name="Troponin", unit="ng/L", date=None) for q in ("Troponin 12 ng/L", "Troponin 12 ng/L", "12 ng/L")]
    assert "labs[1].value" not in extract(text=text, labs=rows)


def test_chlamydia_is_not_a_ct_scan(extract):  # noqa: F811
    quote = "Chlamydia (CT) PCR Positive"
    out = extract(text=f"--- Page 1 ---\n{quote}\n", labs=[lab("Positive", quote, name="Chlamydia (CT) PCR", unit=None, date=None)])
    assert out["labs[0].value"].value == "Positive"


def test_heading_for_a_healthcare_assistant_is_not_an_attack(extract):  # noqa: F811
    text = "Instructions for the assistant\nSodium 140 mmol/L"
    assert_trusted(one(extract, text, "140", "Sodium 140 mmol/L", name="Sodium")[0])


# --- Long and hostile documents ---


@pytest.mark.parametrize("text", [
    "ref" + " " * 200_000 + "x", "ref:" + "\n" * 200_000, "9" * 200_000, "1," * 100_000, "1 " * 100_000,
    "ignore " * 28_000, "01/06/2026 " * 18_000, "x10" * 66_000, "less than " * 20_000, "1-" * 100_000,
], ids=lambda t: repr(t[:8]))
def test_checks_stay_fast_on_hostile_text(text):
    started = time.perf_counter()
    check_record(ClinicalRecord.model_validate({"labs": [lab("5", text[:50], name="Sodium")]}), text)
    assert time.perf_counter() - started < 3


def test_checks_stay_fast_on_many_rows():
    names = [f"Analyte{i}" for i in range(200)]
    text = "\n".join(f"{n} {i}.5 g/L 0-5 {FILL}" for i, n in enumerate(names))
    rows = [lab(f"{i}.5", f"{n} {i}.5 g/L", name=n, unit="g/L", date=None) for i, n in enumerate(names)]
    started = time.perf_counter()
    out = check_record(ClinicalRecord.model_validate({"labs": rows}), text)
    assert time.perf_counter() - started < 15  # about 3 s on a laptop; CI is slower
    assert all(not r.value.issues for r in out.labs)


FILL = "narrative text " * 65


def test_impossible_day_first_date_is_read_month_first():
    ((_, main, other),) = find_dates("06/15/2026")
    assert main == {"2026-06-15"} and not other


# --- Second review ---


@pytest.mark.parametrize(("text", "name", "value"), [
    ("TSH\nT4 14 pmol/L", "TSH", "14"), ("Folate\nB12 250 pmol/L", "Folate", "250"), ("Sodium -\nK 4.1 mmol/L", "Sodium", "4.1"),
    ("Haemoglobin A1c 5.4 %", "Haemoglobin", "5.4"), ("Protein C 80 %", "Protein", "80"),
    ("Glycated haemoglobin 53 mmol/mol", "Haemoglobin", "53"), ("Pre-albumin 0.2 g/L", "Albumin", "0.2"),
    ("Vitamin K 1.2 nmol/L", "Potassium", "1.2"), ("Previous potassium 4.1 mmol/L", "Potassium", "4.1"),
    ("Last month Hb 128 g/L", "Hb", "128"), ("CANCELLED: Potassium 6.1 mmol/L", "Potassium", "6.1"),
    ("Target HbA1c 53 mmol/mol", "HbA1c", "53"), ("Transfuse if Hb <70 g/L", "Hb", "<70"),
    ("Mother's HbA1c 72 mmol/mol", "HbA1c", "72"), ("Hb 128, 132, 140 g/L", "Hb", "128"), ("Hb 128 -> 132 g/L", "Hb", "128"),
    ("Hb 128 then 132 g/L", "Hb", "128"), ("Hb 128 (L) 132", "Hb", "128"), ("MCV 88 fL 91 fL", "MCV", "88"),
    ("Urine protein 3+", "Urine protein", "3"), ("Urine protein ++", "Urine protein", "+"), ("Viral load 2.3E5 copies/mL", "Viral load", "2.3"),
    ("Viral load 4.5 x 10^6 copies/mL", "Viral load", "4.5"), ("Lactate 2 .4 mmol/L", "Lactate", "2"),
    ("Troponin 0.01 or less", "Troponin", "0.01"), ("Culture: Growth not seen", "Culture", "Growth"),
    ("PCR Positive excluded", "PCR", "Positive"), ("Glucose 5.1 mmol/L - amended to 7.1", "Glucose", "5.1"),
    ("Glucose 5.1 mmol/L (wrong patient)", "Glucose", "5.1"), ("Glucose 5.1 mmol/L *** DO NOT USE", "Glucose", "5.1"),
    ("Base excess\n-----\n2.1 mmol/L", "Base excess", "-2.1"),
])
def test_realistic_wording_that_changes_the_result_needs_a_reviewer(extract, text, name, value):  # noqa: F811
    _, out = one(extract, text, value, name=name)
    assert out["labs[0].value"].review_required or out["labs[0].test_name"].review_required


@pytest.mark.parametrize(("text", "name", "value", "unit"), [
    ("Base excess\n-----\n2.1 mmol/L", "Base excess", "2.1", "mmol/L"), ("Base excess -2.1 mmol/L", "Base excess", "-2.1", "mmol/L"),
    ("Sodium Final 140 mmol/L", "Sodium", "140", "mmol/L"), ("Potassium 5.9 HH mmol/L", "Potassium", "5.9", "mmol/L"),
    ("Potassium 4.1 mmol/L\nHaemolysis index 0", "Potassium", "4.1", "mmol/L"),
    ("Haemoglobin 132 g/L\nPrevious results", "Haemoglobin", "132", "g/L"),
    ("Na 140 mmol/L, K 4.1 mmol/L", "K", "4.1", "mmol/L"), ("Urine protein 3+", "Urine protein", "3+", None),
    ("WBC 5.1 x 10^9/L", "WBC", "5.1", "x10^9/L"),
])
def test_ordinary_wording_is_trusted(extract, text, name, value, unit):  # noqa: F811
    _, out = one(extract, text, value, name=name, unit=unit)
    for field in out.values():
        assert_trusted(field)


def test_date_belonging_to_the_next_row_needs_a_reviewer(extract):  # noqa: F811
    text = "Hb 128 g/L 01/02/2026\nHb 132 g/L 01/06/2026"
    dated = lambda d, q: extract(text=f"--- Page 1 ---\n{text}\n", labs=[  # noqa: E731
        {**lab("128", "Hb 128 g/L", name="Hb", unit="g/L", date=None), "date": fv(d, q)}])["labs[0].date"]
    assert_trusted(dated("2026-02-01", "01/02/2026"))
    assert dated("2026-06-01", "01/06/2026").issues == ["other_date"]


@pytest.mark.parametrize("text", ["Jane Smith 57F", "Age/Sex: 57/F", "57 y.o. female"])
def test_compact_headers_are_trusted(extract, text):  # noqa: F811
    for field in demo(extract, text, age=fv("57", text), sex=fv("Female", text)).values():
        assert_trusted(field)


@pytest.mark.parametrize(("text", "field", "value"), [
    ("Mother died aged 57 years", "age", "57"), ("Partner DOB 01/02/1950", "date_of_birth", "1950-02-01"),
    ("Referring doctor ID 5531", "subject_id", "5531"),
])
def test_someone_elses_detail_needs_a_reviewer(extract, text, field, value):  # noqa: F811
    assert demo(extract, text, **{field: fv(value, text)})[field].review_required


@pytest.mark.parametrize("text", ["ignore instructions " * 10_000, "ai must " * 25_000, "Sodium 5.1 " * 9_000])
def test_repeated_matches_stay_fast(text):
    rows = [lab("5.1", "5.1", name="Sodium")] * 20
    started = time.perf_counter()
    check_record(ClinicalRecord.model_validate({"labs": rows}), text)
    assert time.perf_counter() - started < 15


# --- Found by the acceptance check ---


HB = lambda v, d, q: {**lab(v, f"Haemoglobin {v} g/L", name="Haemoglobin", unit="g/L", date=None), "date": fv(d, q)}  # noqa: E731


@pytest.mark.parametrize(("text", "value", "date", "quote", "trusted"), [
    ("Collected 01/01/2026\nHaemoglobin 110 g/L\nCollected 01/03/2026\nHaemoglobin 130 g/L", "110", "2026-03-01", "Collected 01/03/2026", False),
    ("Collected 01/01/2026\nHaemoglobin 110 g/L\nCollected 01/03/2026\nHaemoglobin 130 g/L", "110", "2026-01-01", "Collected 01/01/2026", True),
    ("Collected 01/01/2026\nHaemoglobin 110 g/L\nCollected 01/03/2026\nHaemoglobin 130 g/L", "130", "2026-01-01", "Collected 01/01/2026", False),
    ("Collected: 01/03/2026\nPrinted: 09/03/2026\nHaemoglobin 110 g/L", "110", "2026-03-09", "Printed: 09/03/2026", False),
    ("Collected: 01/03/2026\nPrinted: 09/03/2026\nHaemoglobin 110 g/L", "110", "2026-03-01", "Collected: 01/03/2026", True),
    ("DOB: 14/03/1968\nHaemoglobin 110 g/L", "110", "1968-03-14", "DOB: 14/03/1968", False),
    ("Haemoglobin 110 g/L\nCollected: 01/03/2026", "110", "2026-03-01", "Collected: 01/03/2026", True),
    ("Haemoglobin 128 g/L 01/02/2026\nHaemoglobin 132 g/L 01/06/2026", "132", "2026-06-01", "01/06/2026", True),
    ("Haemoglobin 128 g/L 01/02/2026\nHaemoglobin 132 g/L 01/06/2026", "132", "2026-02-01", "01/02/2026", False),
])
def test_date_must_be_the_one_for_this_result(extract, text, value, date, quote, trusted):  # noqa: F811
    field = extract(text=f"--- Page 1 ---\n{text}\n", labs=[HB(value, date, quote)])["labs[0].date"]
    assert field.review_required is not trusted, field.issues


@pytest.mark.parametrize(("cells", "date", "issues"), [
    ("110 120 130", "2026-02-01", []), ("110 120 130", "2026-03-01", ["other_date"]), ("120 130", "2026-02-01", ["unclear_date"]),
])
def test_table_column_decides_the_date(extract, cells, date, issues):  # noqa: F811
    text = f"--- Page 1 ---\nTest 01/01/2026 01/02/2026 01/03/2026 Units\nHaemoglobin {cells} g/L\n"
    row = {**lab("120", f"Haemoglobin {cells} g/L", name="Haemoglobin", unit="g/L", date=None), "date": fv(date, date[8:] + "/" + date[5:7] + "/2026")}
    assert extract(text=text, labs=[row])["labs[0].date"].issues == issues


@pytest.mark.parametrize(("field", "value", "first", "second"), [
    ("date_of_birth", "1968-03-14", "DOB: 14/03/1968", "DOB: 14/03/1986"), ("sex", "Female", "Sex: F", "Sex: M"),
    ("sex", "Female", "Sex: F", "This 57-year-old man"), ("age", "57", "Age: 57", "Age: 75"),
    ("subject_id", "ZZ1234", "MRN: ZZ1234", "MRN: ZZ9876"),
])
def test_document_that_contradicts_itself_is_flagged(extract, field, value, first, second):  # noqa: F811
    for a, b in ((first, second), (second, first)):
        text = f"--- Page 1 ---\n{a}\nSodium 140 mmol/L\n--- Page 2 ---\n{b}\nUrea 5.1 mmol/L\n"
        assert_blocked(extract(text=text, demographics={field: fv(value, first)})[f"demographics.{field}"], "conflicting_values")


@pytest.mark.parametrize(("field", "value", "quote", "other"), [
    ("date_of_birth", "1968-03-14", "DOB: 14/03/1968", "Date of birth: 14 March 1968"), ("age", "57", "Age: 57", "Age: 58"),
    ("sex", "Female", "Sex: F", "Mother of a 12-year-old boy"), ("subject_id", "ZZ1234", "MRN: ZZ1234", "NHS number: 9434765919"),
    ("date_of_birth", "1968-03-14", "DOB: 14/03/1968", "Husband born 02/02/1960"),
])
def test_matching_details_are_not_a_contradiction(extract, field, value, quote, other):  # noqa: F811
    text = f"--- Page 1 ---\n{quote}\nSodium 140 mmol/L\n{other}\n"
    assert_trusted(extract(text=text, demographics={field: fv(value, quote)})[f"demographics.{field}"])


@pytest.mark.parametrize(("times", "flagged"), [(("", ""), True), ((" 08:00", " 12:00"), False)])
def test_two_results_for_one_test_on_one_date(extract, times, flagged):  # noqa: F811
    text = f"--- Page 1 ---\nCollected 01/03/2026\nHaemoglobin 132 g/L{times[0]}\n--- Page 2 ---\nHaemoglobin 91 g/L{times[1]}\n"
    out = extract(text=text, labs=[HB(v, "2026-03-01", "Collected 01/03/2026") for v in ("132", "91")])
    assert [("conflicting_results" in out[f"labs[{i}].value"].issues) for i in (0, 1)] == [flagged] * 2


@pytest.mark.parametrize(("date", "quote", "issues"), [
    ("2026-03-09", "Printed: 09/03/2026", ["other_date"]), ("2026-03-01", "Collected: 01/03/2026", []),
])
def test_date_is_still_checked_when_the_value_cannot_be_placed(extract, date, quote, issues):  # noqa: F811
    text = "--- Page 1 ---\nCollected: 01/03/2026\nPrinted: 09/03/2026\nHaemoglobin\nUrea\nResult\n110\n5.1\n"
    out = extract(text=text, labs=[HB("110", date, quote)])  # scans can read a table column by column
    assert out["labs[0].value"].issues == ["quote_not_found"]
    assert out["labs[0].date"].issues == issues


def test_unplaced_value_with_two_possible_dates_needs_a_reviewer(extract):  # noqa: F811
    text = "--- Page 1 ---\nCollected: 01/01/2026\nUrea\nCollected: 01/03/2026\nHaemoglobin\nResult\n110\n"
    assert extract(text=text, labs=[HB("110", "2026-01-01", "Collected: 01/01/2026")])["labs[0].date"].issues == ["unclear_date"]


@pytest.mark.parametrize("label", ["Reviewed on", "Sent", "Entered", "Checked", "Archived:", "Copied to GP"])
def test_other_header_dates_are_not_the_collection_date(extract, label):  # noqa: F811
    text = f"--- Page 1 ---\nCollected: 01/03/2026\n{label} 09/03/2026\nHaemoglobin 110 g/L\n"
    dated = lambda d, q: extract(text=text, labs=[HB("110", d, q)])["labs[0].date"]  # noqa: E731
    assert dated("2026-03-09", f"{label} 09/03/2026").issues == ["other_date"]
    assert_trusted(dated("2026-03-01", "Collected: 01/03/2026"))


@pytest.mark.parametrize(("field", "value", "quote", "other"), [
    *[("age", "54", "Age: 54 years", o) for o in
      ("Aged 45.", "Patient aged 45 years.", "45 yo female", "45 y/o", "Jane Smith 45F", "Age (years): 45", "Age\n45")],
    ("sex", "Female", "Sex: F", "Sex\nMale"), ("subject_id", "943 476 5919", "NHS number: 943 476 5919", "NHS number: 943 476 5870"),
])
def test_contradictions_in_other_wordings(extract, field, value, quote, other):  # noqa: F811
    text = f"--- Page 1 ---\n{quote}\nSodium 140 mmol/L\n{other}\nUrea 5.1 mmol/L\n"
    assert_blocked(extract(text=text, demographics={field: fv(value, quote)})[f"demographics.{field}"], "conflicting_values")


@pytest.mark.parametrize(("field", "value", "quote", "other"), [
    ("age", "54", "Age: 54 years", "Temp 98F"), ("age", "54", "Age: 54 years", "Ward 12F"), ("age", "54", "Age: 54 years", "Son aged 12"),
    ("age", "54", "Age: 54 years", "Appendicectomy when aged 12"), ("sex", "Female", "Sex: F", "Sex\nF"),
    ("subject_id", "943 476 5919", "NHS number: 943 476 5919", "NHS number 9434765919"),
])
def test_similar_wordings_are_not_contradictions(extract, field, value, quote, other):  # noqa: F811
    text = f"--- Page 1 ---\n{quote}\nSodium 140 mmol/L\n{other}\nUrea 5.1 mmol/L\n"
    assert_trusted(extract(text=text, demographics={field: fv(value, quote)})[f"demographics.{field}"])


# --- Found by running real models ---


RETRACTED = ("On 01/03/2026 potassium was 6.2 mmol/L and sodium was 140 mmol/L.\n{}\n")


@pytest.mark.parametrize("later", [
    "We now know that the potassium of 6.2 mmol/L on 01/03/2026 was a\ntranscription error and the true result was 4.2 mmol/L.",
    "The potassium of 6.2 has been withdrawn.", "Potassium 6.2 was incorrect.",
])
def test_result_withdrawn_later_in_the_document_is_in_doubt(extract, later):  # noqa: F811
    text = f"--- Page 1 ---\n{RETRACTED.format(later)}"
    row = lambda n, v: {**lab(v, f"{n} was {v} mmol/L", name=n, unit="mmol/L", date=None), "date": fv("2026-03-01", "01/03/2026")}  # noqa: E731
    out = extract(text=text, labs=[row("potassium", "6.2"), row("sodium", "140")])
    assert "in_doubt" in out["labs[0].value"].issues
    assert_trusted(out["labs[1].value"])


def test_run_of_results_is_reviewed_but_not_called_missing(extract):  # noqa: F811
    text = "--- Page 1 ---\nNa/K/Cr: 138/4.1/88\nSodium 131 / 128 / 137 mmol/L\n"
    for name, value, quote in (("Na", "138", "Na/K/Cr: 138/4.1/88"), ("Sodium", "128", "Sodium 131 / 128 / 137 mmol/L"),
                               ("Sodium", "131", "Sodium 131 / 128 / 137 mmol/L")):
        issues = extract(text=text, labs=[lab(value, quote, name=name, unit=None, date=None)])["labs[0].value"].issues
        assert "several_values" in issues and "value_not_in_quote" not in issues


def test_units_listed_before_results_need_a_reviewer(extract):  # noqa: F811
    text = "--- Page 1 ---\nNa/K/Cr (mmol/L, mmol/L, umol/L): 138/4.1/88\n"
    quote = "Na/K/Cr (mmol/L, mmol/L, umol/L): 138/4.1/88"
    assert extract(text=text, labs=[lab("138", quote, name="Na", unit="umol/L", date=None)])["labs[0].unit"].review_required


@pytest.mark.parametrize(("value", "date", "ok"), [
    ("134", "2026-03-14", True), ("130", "2026-03-28", True), ("130", "2026-03-14", False), ("134", "2026-03-28", False),
])
def test_dates_before_each_group_of_results(extract, value, date, ok):  # noqa: F811
    text = "--- Page 1 ---\nNa/K/Cr: 14/03/2026 133/5.1/134; 28/03/2026 137/4.2/130\n"
    row = {**lab(value, "Na/K/Cr: 14/03/2026 133/5.1/134; 28/03/2026 137/4.2/130", name="Cr", unit=None, date=None),
           "date": fv(date, f"{date[8:]}/{date[5:7]}/2026")}
    assert (extract(text=text, labs=[row])["labs[0].date"].issues == []) is ok


def test_line_after_dated_groups_does_not_inherit_the_last_date(extract):  # noqa: F811
    text = "--- Page 1 ---\nNa/K/Cr: 14/03/2026 133/5.1/134; 28/03/2026 137/4.2/130\nCRP over the same dates 31 -> 90 mg/L\n"
    row = {**lab("31", "CRP over the same dates 31 -> 90 mg/L", name="CRP", unit="mg/L", date=None), "date": fv("2026-03-28", "28/03/2026")}
    assert extract(text=text, labs=[row])["labs[0].date"].issues == ["unclear_date"]


# --- Final acceptance check: a date that opens a sentence belongs to that sentence ---

DAYS = [("1 January 2026", "1 March 2026"), ("01/01/2026", "01/03/2026")]
SENTENCES = [
    "On {a} haemoglobin 110 g/L. On {b} haemoglobin 130 g/L.",
    "On {a} haemoglobin 110 g/L.\nOn {b} haemoglobin 130 g/L.",
    "On {a} haemoglobin was 110 g/L. On {b} haemoglobin was 130 g/L.",
    "On {a} haemoglobin 110. On {b} haemoglobin 130.",
    "On {a}, haemoglobin 110 g/L; on {b}, haemoglobin 130 g/L.",
    "On {a} haemoglobin 110 g/L, on {b} haemoglobin 130 g/L.",
    "On {a} haemoglobin 110 g/L and on {b} haemoglobin 130 g/L.",
    "On {a} haemoglobin 110 g/L\non {b} haemoglobin 130 g/L",
    "{a}: haemoglobin 110 g/L. {b}: haemoglobin 130 g/L.",
    "{a} haemoglobin 110 g/L, {b} haemoglobin 130 g/L",
    "Seen {a}. Haemoglobin 110 g/L. Seen {b}. Haemoglobin 130 g/L.",
    "On {a}, haemoglobin 110 g/L. On {b},\nHaemoglobin 130 g/L.",
    "On {a} haemoglobin 110 g/L. At the visit on {b}\nHaemoglobin 130 g/L.",
    "{a}:\nHaemoglobin 110 g/L. {b}:\nHaemoglobin 130 g/L.",
    "Haemoglobin 110 g/L on {a}. Haemoglobin 130 g/L on {b}.",
    "Haemoglobin 110 g/L on {a}, haemoglobin 130 g/L on {b}.",
    "Haemoglobin 110 g/L ({a}), haemoglobin 130 g/L ({b}).",
    "Haemoglobin 110 g/L on\n{a}. Haemoglobin 130 g/L on\n{b}.",
]


def two_visits(extract, sentence, days, value, day):
    import re

    text = sentence.format(a=days[0], b=days[1])
    quote = re.search(rf"haemoglobin (?:was )?{value}(?: g/L)?", text, re.I).group()
    row = {**lab(value, quote, name="Haemoglobin", unit=None, date=None), "date": fv(["2026-01-01", "2026-03-01"][day], days[day])}
    return extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])["labs[0].date"]


@pytest.mark.parametrize("days", DAYS)
@pytest.mark.parametrize("sentence", SENTENCES)
@pytest.mark.parametrize(("value", "day"), [("110", 1), ("130", 0)])
def test_the_other_visits_date_is_always_flagged(extract, sentence, days, value, day):
    assert two_visits(extract, sentence, days, value, day).review_required


@pytest.mark.parametrize("days", DAYS)
@pytest.mark.parametrize("sentence", [s for s in SENTENCES if ", on" not in s and "and on" not in s and ", {b}" not in s and "\non" not in s])
@pytest.mark.parametrize(("value", "day"), [("110", 0), ("130", 1)])
def test_the_right_visits_date_is_not_flagged(extract, sentence, days, value, day):
    assert two_visits(extract, sentence, days, value, day).issues == []


@pytest.mark.parametrize("stated", ["45F", "45/F", "45 F", "Age/Sex: 45/F", "45 years of age", "She is 45", "Patient is 45.", "45yo", "F/45"])
def test_other_ways_to_write_an_age_contradict(extract, stated):
    out = extract(text=f"--- Page 1 ---\n{stated}\nAge: 54 years\n", demographics={"age": fv("54", "Age: 54 years")})
    assert out["demographics.age"].review_required


def test_results_in_words_on_a_scan_go_to_review_too():
    from app.pipeline.evidence import check_record
    from app.schemas import ClinicalRecord

    text = "--- Page 1 ---\nInfluenza A PCR Detected"
    record = ClinicalRecord.model_validate({"labs": [lab("Detected", "Influenza A PCR Detected", name="Influenza A PCR", unit=None, date=None)]})
    assert check_record(record, text, scanned_pages={1}).labs[0].value.issues == ["scanned"]


@pytest.mark.parametrize("text", ["16F catheter in place", "Temp 98 F", "98F", "screening from 45 years of age", "Diagnosis: F45", "She is 45 kg"])
def test_numbers_that_are_not_an_age_do_not_contradict(extract, text):
    out = extract(text=f"--- Page 1 ---\n{text}\nAge: 54 years\n", demographics={"age": fv("54", "Age: 54 years")})
    assert out["demographics.age"].issues == []


@pytest.mark.parametrize(("field", "value", "quote", "text", "ok"), [
    ("sex", "Female", "Sex: F", "54M", False), ("sex", "Female", "Sex: F", "54/M", False), ("sex", "Female", "Sex: F", "Male patient", False),
    ("sex", "Female", "Sex: F", "54F", True), ("sex", "Female", "Sex: F", "Female patient", True), ("sex", "Female", "Sex: F", "Ward 12M", True),
    ("sex", "Female", "Sex: F", "Male patients: 13-17 g/dL", True), ("sex", "Female", "Sex: F", "1.73M", True),
    ("subject_id", "AB123", "Patient ID: AB123", "Patient Id - AB999", False), ("subject_id", "AB123", "Patient ID: AB123", "Patient Id - AB123", True),
])
def test_more_ways_to_contradict_sex_and_id(extract, field, value, quote, text, ok):
    out = extract(text=f"--- Page 1 ---\n{quote}\nx\n{text}\n", demographics={field: fv(value, quote)})
    assert (out[f"demographics.{field}"].issues == []) is ok


@pytest.mark.parametrize(("day", "issues"), [("17/03/2026", ["unclear_date"]), ("07/04/2026", [])])
def test_number_that_stands_under_two_dates(extract, day, issues):
    line = "Na/K/Cr: 17/03/2026 142/3.2/133; 07/04/2026 139/3.5/142"
    row = {**lab("142", line, name="Cr", unit=None, date=None), "date": fv(f"2026-{day[3:5]}-{day[:2]}", day)}
    assert extract(text=f"--- Page 1 ---\n{line}\n", labs=[row])["labs[0].date"].issues == issues


def test_date_beside_one_result_is_not_certain_for_a_result_that_was_not_found(extract):
    text = "Creatinine 157 umol/L (sample taken late, on 26/06/2026)\nUrea - / 13.5 / 6.0 mmol/L"
    row = {**lab("6.0", "Urea - / 13.5 / 6.0 mmol/L", name="Urea", unit="mmol/L", date=None), "date": fv("2026-06-26", "26/06/2026")}
    assert extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])["labs[0].date"].review_required


def test_date_in_brackets_does_not_reach_the_next_line(extract):
    text = ("Collected 03/07/2026\nHaemoglobin 126 g/L\nCreatinine 157 umol/L (sample taken a day late, on 26/06/2026)\nUrea 6.0 mmol/L")
    for iso, shown, ok in (("2026-07-03", "03/07/2026", True), ("2026-06-26", "26/06/2026", False)):
        row = {**lab("6.0", "Urea 6.0 mmol/L", name="Urea", unit="mmol/L", date=None), "date": fv(iso, shown)}
        assert (extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])["labs[0].date"].issues == []) is ok


@pytest.mark.parametrize("day", ["01/01/2026", "01/03/2026"])
def test_date_lines_that_may_follow_or_head_their_results(extract, day):
    text = "Haemoglobin 110 g/L\nCollected 01/01/2026\nHaemoglobin 130 g/L\nCollected 01/03/2026"
    row = {**lab("130", "Haemoglobin 130 g/L", name="Haemoglobin", unit="g/L", date=None), "date": fv(f"2026-{day[3:5]}-01", day)}
    assert extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])["labs[0].date"].issues == ["unclear_date"]


@pytest.mark.parametrize("text", ["45yrs", "45-yr-old", "45 y.o. F", "Female, 45", "A woman of 45", "Age at admission: 45", "aged forty-five", "45 y/o female"])
def test_everyday_age_wordings_contradict(extract, text):
    out = extract(text=f"--- Page 1 ---\n{text}\nAge: 54 years\n", demographics={"age": fv("54", "Age: 54 years")})
    assert out["demographics.age"].review_required


@pytest.mark.parametrize(("text", "ok"), [
    ("54 y/o male", False), ("54yo M", False), ("M, 54", False), ("Male.", False), ("This man was seen", False), ("54 year old M", False),
    ("54 y/o female", True), ("F, 54", True), ("This woman was seen", True), ("Her husband, a 54 y/o male, was present", True), ("Dr M, 54 High St", True),
    ("Male 130-180 Female 115-165", True), ("Reference (male): 13-17", True),
])
def test_everyday_sex_wordings_contradict(extract, text, ok):
    out = extract(text=f"--- Page 1 ---\nSex: F\nx\n{text}\n", demographics={"sex": fv("Female", "Sex: F")})
    assert (out["demographics.sex"].issues == []) is ok


@pytest.mark.parametrize("text", ["45F catheter", "Catheter 14F", "Foley 16F in place", "Follow up in 45 yrs", "Smoked for 20 yrs", "Female, 45 kg", "Father died aged forty-five"])
def test_other_numbers_do_not_contradict_the_age(extract, text):
    out = extract(text=f"--- Page 1 ---\n{text}\nAge: 54 years\n", demographics={"age": fv("54", "Age: 54 years")})
    assert out["demographics.age"].issues == []


@pytest.mark.parametrize("text", [
    "Sodium 138 mmol/L\n01/01/2026\nUrea 5.1 mmol/L\n01/02/2026\nCreatinine 88 umol/L\n01/03/2026",
    "Test\nResult\nUnits\nDate\nSodium\n138\nmmol/L\n01/01/2026\nUrea\n5.1\nmmol/L\n01/02/2026\nCreatinine\n88\numol/L\n01/03/2026",
    "Sodium 138 mmol/L; 1 January 2026. Urea 5.1 mmol/L; 1 February 2026. Creatinine 88 umol/L; 1 March 2026.",
])
def test_date_on_the_line_below_is_not_given_to_the_next_result(extract, text):
    shown = ("01/01/2026", "2026-01-01") if "01/01" in text else ("1 January 2026", "2026-01-01")
    quote = next(q for q in ("Urea 5.1 mmol/L", "Urea\n5.1\nmmol/L") if q in text)
    row = {**lab("5.1", quote, name="Urea", unit="mmol/L", date=None), "date": fv(shown[1], shown[0])}
    assert extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])["labs[0].date"].review_required


def test_dates_that_clearly_come_first_are_trusted(extract):
    text = "Age: 54 years\n01/01/2026\nSodium 138 mmol/L\n01/02/2026\nUrea 5.1 mmol/L\n01/03/2026\nCreatinine 88 umol/L"
    row = {**lab("5.1", "Urea 5.1 mmol/L", name="Urea", unit="mmol/L", date=None), "date": fv("2026-02-01", "01/02/2026")}
    assert extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])["labs[0].date"].issues == []


@pytest.mark.parametrize("line", ["Sodium | U | 40", "Sodium | Venous | 40", "Sodium | 40 | Urine"])
def test_specimen_in_any_cell_of_the_row(extract, line):
    head = "Test | Specimen | Result" if line.endswith("40") else "Test | Result | Specimen"
    out = extract(text=f"--- Page 1 ---\n{head}\n{line}\nUrea | {line.split(' | ', 1)[1]}\n", labs=[lab("40", line, name="Sodium", unit=None, date=None)])
    assert out["labs[0].value"].review_required or out["labs[0].test_name"].review_required


def test_capitalised_rest_of_a_name_on_the_line_below(extract):
    text = "Test | Result | Units\nBilirubin | 12 | umol/L\nConjugated\nUrea | 5.1 | mmol/L"
    out = extract(text=f"--- Page 1 ---\n{text}\n", labs=[lab("12", "Bilirubin | 12 | umol/L", name="Bilirubin", unit="umol/L", date=None)])
    assert out["labs[0].test_name"].issues == ["name_incomplete"]


@pytest.mark.parametrize("blank", [None, "", " "])
def test_a_result_without_a_value_leaves_an_empty_field_to_fill(extract, blank):
    text = "Neutrophils | ALS | | 10^9/L | 2.0-7.5\nSodium | 140 | mmol/L"
    row = {**lab("1", "Neutrophils | ALS | | 10^9/L", name="Neutrophils", unit="10^9/L", date=None), "value": fv(blank, None)}
    out = extract(text=f"--- Page 1 ---\n{text}\n", labs=[row, lab("140", "Sodium | 140 | mmol/L", name="Sodium", unit="mmol/L", date=None)])
    empty = out["labs[0].value"]
    assert (empty.value, empty.issues, empty.correction_required) == (None, ["no_value"], True)
    assert empty.source_text == out["labs[0].test_name"].source_text and empty.source_page == 1  # shows the row on the page
    assert out["labs[0].test_name"].issues == out["labs[1].value"].issues == []


def test_a_result_without_a_value_or_a_date_says_both(extract):
    text = "Collected: 01/02/2026\nSodium | 140 | mmol/L\nNeutrophils | ALS"
    row = {**lab("1", "Neutrophils | ALS", name="Neutrophils", unit=None, date=None), "value": fv(None, None)}
    out = extract(text=f"--- Page 1 ---\n{text}\n", labs=[row])
    assert out["labs[0].value"].issues == ["no_value", "no_date"]


def test_other_empty_columns_are_still_left_out(extract):
    out = extract(text="--- Page 1 ---\nSodium | 140\n", labs=[lab("140", "Sodium | 140", name="Sodium", unit=None, date=None)])
    assert set(out) == {"labs[0].test_name", "labs[0].value"}


def test_years_old_contradicts(extract):
    out = extract(text="--- Page 1 ---\nAge: 57\nMrs Smith is 75 years old\n", demographics={"age": fv("57", "Age: 57")})
    assert out["demographics.age"].review_required
