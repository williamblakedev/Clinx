"""Row matching and scoring for the benchmarks and the saved-document evaluation."""

from __future__ import annotations

import pytest

from app.pipeline import llm
from app.schemas import ClinicalRecord, FieldValue, Lab
from scripts import evaluate_model, row_benchmark, scoring
from scripts.scoring import score, summarise
from tests.test_api import _put, admin, doc, reviewer, sample_pdf  # noqa: F401


def lab(name, value, when="2026-06-01", unit="mmol/L", confidence=0.95):
    fv = lambda v: FieldValue(value=v, confidence=confidence)  # noqa: E731
    return Lab(test_name=fv(name), value=fv(value), unit=fv(unit), date=fv(when))


TRUTH = ClinicalRecord(labs=[lab("Sodium", "140"), lab("Potassium", "4.1"), lab("Urea", "5.0")])


def test_one_extra_row_does_not_make_later_rows_wrong():
    got = ClinicalRecord(labs=[lab("Chloride", "101"), *TRUTH.labs])
    c = score(TRUTH, got).counts()
    assert c["exact_rows"] == (3, 3) and c["missed_rows"] == (0, 3) and c["invented_rows"] == (1, 4)
    assert c["silent_error_rate"] == (4, 16)  # only the invented row's own four fields


def test_missed_row_is_counted_once_and_order_does_not_matter():
    c = score(TRUTH, ClinicalRecord(labs=[TRUTH.labs[2], TRUTH.labs[0]])).counts()
    assert c["exact_rows"] == (2, 3) and c["missed_rows"] == (1, 3) and c["silent_error_rate"][0] == 0


def test_repeat_tests_pair_by_date_and_value():
    truth = ClinicalRecord(labs=[lab("Hb", "132", "2026-06-01"), lab("Hb", "128", "2025-06-01")])
    got = ClinicalRecord(labs=[lab("Haemoglobin", "128", "01/06/2025"), lab("Hemoglobin", "132", "1 Jun 2026")])
    assert score(truth, got).counts()["exact_rows"] == (2, 2)


def test_flagged_error_is_not_silent():
    wrong = ClinicalRecord(labs=[lab("Sodium", "104", confidence=0.39)])
    c = score(ClinicalRecord(labs=TRUTH.labs[:1]), wrong).counts()
    assert c["silent_error_rate"] == (0, 0) and c["coverage"] == (0, 4) and c["exact_rows"] == (0, 1)


@pytest.mark.parametrize(("kind", "truth", "got", "expected"), [
    ("value", "5.0", "5", True), ("value", "<5", "5", False), ("value", "-2.1", "2.1", False),
    ("value", "1:80", "1:320", False), ("value", "Not detected", "Detected", False), ("value", "13.2", "132", False),
    ("unit", "x10^9/L", "10^9/L", True), ("unit", "g/L", "g/dL", False), ("unit", "umol/L", "µmol/L", True),
    ("date", "2026-06-01", "01/06/2026", True), ("date", "2026-06-01", "2026-06-02", False),
    ("test_name", "Haemoglobin", "HbA1c", False), ("value", "5", None, False), ("value", None, "5", False),
])
def test_same(kind, truth, got, expected):
    assert scoring.same(kind, truth, got) is expected


def test_no_errors_still_leaves_uncertainty():
    s = summarise([score(TRUTH, TRUTH)] * 5)["silent_error_rate"]
    assert s["rate"] == 0 and 0 < s["high"] < 0.1


def test_saved_document_evaluation_matches_rows(api, reviewer, doc, monkeypatch):  # noqa: F811
    """Problem 7 end to end: the candidate model returns one extra lab first."""
    _put(api, doc, reviewer, validate=True)
    real = llm.extract_clinical_record

    def with_extra_row(*args, **kwargs):
        record, *rest = real(*args, **{**kwargs, "router": None})
        record.labs.insert(0, lab("Chloride", "101"))
        return (record, *rest)

    monkeypatch.setattr(evaluate_model.llm_mod, "extract_clinical_record", with_extra_row)
    result = evaluate_model.evaluate("anthropic", "x", limit=1)
    assert result["incorrect"] == 0 and result["missing"] == 0 and result["exact_match_accuracy"] == 1.0
    assert result["invented"] == 4


def test_spending_stops_before_the_limit():
    meter = row_benchmark.Meter(0.10)
    with pytest.raises(row_benchmark.OverBudget):
        for _ in range(100):
            meter.start(0.03)
            meter.finish(0.03, 0.02)
    assert 0.06 <= meter.spent <= 0.10


# --- Found by review: the scorer and the spending limit were too lenient ---


@pytest.mark.parametrize(("kind", "truth", "got", "expected"), [
    ("value", "138/86", "138/40", False), ("value", "138/86", "138 / 86", True), ("value", "138/86", "138", False),
    ("value", "13.2 g/L", "13.2 g/dL", False), ("value", "13.2", "13.2 g/dL", True),
    ("test_name", "Lymphocytes %", "Lymphocytes", False),
])
def test_scorer_is_strict(kind, truth, got, expected):
    assert scoring.same(kind, truth, got) is expected


PROMPT = "x" * 3000


def _call(cost=0.001, raises=None):
    calls = []

    def call(provider, model, prompt):
        calls.append(model)
        if raises:
            raise raises
        return row_benchmark.Completion("{}", model, [(model, 100, 100)])

    return call, calls


def test_unknown_price_makes_no_calls_at_all():
    call, calls = _call()
    paid = row_benchmark.metered(call, row_benchmark.Meter(5.0), {})
    for _ in range(3):
        with pytest.raises(row_benchmark.OverBudget):
            paid("anthropic", "unlisted-model", PROMPT)
    assert calls == []


def test_first_call_is_refused_if_a_full_answer_could_pass_the_limit():
    call, calls = _call()
    with pytest.raises(row_benchmark.OverBudget):
        row_benchmark.metered(call, row_benchmark.Meter(0.10), {})("anthropic", "claude-opus-5-5", PROMPT)
    assert calls == []


def test_a_call_that_may_have_been_billed_is_charged_in_full():
    call, calls = _call(raises=TimeoutError())
    meter = row_benchmark.Meter(2.0)
    paid = row_benchmark.metered(call, meter, {})
    for _ in range(20):
        with pytest.raises((TimeoutError, row_benchmark.OverBudget)):
            paid("anthropic", "claude-opus-5-5", PROMPT)
    assert 1 <= len(calls) <= 3 and 0 < meter.spent <= 2.0


def test_stop_is_permanent():
    meter = row_benchmark.Meter(0.10)
    with pytest.raises(row_benchmark.OverBudget):
        meter.start(0.20)
    with pytest.raises(row_benchmark.OverBudget):
        meter.start(0.01)


def test_sdk_does_not_retry_behind_the_meter(monkeypatch):
    import anthropic
    import httpx2

    from app.config import get_settings
    from app.pipeline.providers.anthropic_provider import call_anthropic

    sent = []

    def handler(request):
        sent.append(request)
        raise httpx2.ReadTimeout("slow", request=request)

    real = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic",
                        lambda **kw: real(**kw, http_client=httpx2.Client(transport=httpx2.MockTransport(handler))))
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test")
    with pytest.raises(anthropic.APITimeoutError):
        call_anthropic("x", "claude-haiku-5-5")
    assert len(sent) == 1


@pytest.mark.parametrize("workers", [1, 8])
def test_dearer_fallback_cannot_pass_the_limit(workers):
    from concurrent.futures import ThreadPoolExecutor

    def full_price(provider, model, prompt):
        size = len(prompt) // 2
        return row_benchmark.Completion("{}", "claude-opus-4-8", [(model, size, 16_000), ("claude-opus-4-8", size, 16_000)])

    meter = row_benchmark.Meter(5.0)
    paid = row_benchmark.metered(full_price, meter, {})

    def attempt(_):
        try:
            paid("anthropic", "claude-opus-5-5", PROMPT)
        except row_benchmark.OverBudget:
            pass

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(attempt, range(60)))
    assert 0 < meter.spent <= 5.0


def test_timeout_status_is_charged():
    error = RuntimeError("timeout")
    error.status_code = 408
    call, _ = _call(raises=error)
    meter = row_benchmark.Meter(5.0)
    with pytest.raises(RuntimeError):
        row_benchmark.metered(call, meter, {})("anthropic", "claude-haiku-5-5", PROMPT)
    assert meter.spent > 0


@pytest.mark.parametrize(("kind", "truth", "got", "expected"), [
    ("sex", "Female", "woman", True), ("sex", "Male", "woman", False), ("sex", "Female", "man", False), ("sex", "Male", "M", True),
    ("test_name", "Na", "Sodium (Na)", True), ("test_name", "TSH", "Thyroid stimulating hormone (TSH)", True),
    ("test_name", "B12", "Vitamin B12", True), ("test_name", "T4", "Free T4", False), ("test_name", "Glucose", "Glucose (fasting)", False),
    ("unit", "x10^9/L", "x10°9/L", True),
])
def test_scorer_accepts_the_same_thing_said_differently(kind, truth, got, expected):
    assert scoring.same(kind, truth, got) is expected


def test_fair_extra_rows_are_not_errors_but_invented_ones_are():
    def record(*rows):
        return ClinicalRecord.model_validate({"labs": [
            {"test_name": {"value": n, "confidence": 0.9}, "value": {"value": v, "confidence": 0.9}} for n, v in rows]})

    truth, optional = record(("Sodium", "140")), record(("Previous potassium", "6.2")).labs
    count = lambda *extra: scoring.score(truth, record(("Sodium", "140"), *extra), optional).rows_invented  # noqa: E731
    assert count(("Previous potassium", "6.2")) == 0
    assert count(("Urate", None)) == 0  # a test listed with no result claims nothing
    assert count(("Potassium", "6.2")) == 1
    assert count(("Previous potassium", "6.9")) == 1


def test_a_perfect_report_has_every_row_right_and_none_extra():
    perfect = lambda *rows: score(TRUTH, ClinicalRecord(labs=list(rows))).counts()["perfect_reports"]  # noqa: E731
    assert perfect(*TRUTH.labs) == (1, 1)
    assert perfect(*TRUTH.labs[:2]) == (0, 1)
    assert perfect(*TRUTH.labs, lab("Chloride", "101")) == (0, 1)
    assert perfect(*TRUTH.labs[:2], lab("Urea", "5.0", when="2026-06-02")) == (0, 1)


def test_optional_row_with_the_wrong_date_or_unit_is_an_error():
    truth = ClinicalRecord(labs=[lab("Sodium", "140")])
    optional = [lab("Previous potassium", "6.2", when=None)]
    invented = lambda **kw: score(truth, ClinicalRecord(labs=[lab("Sodium", "140"), lab("Previous potassium", "6.2", **kw)]), optional).rows_invented  # noqa: E731
    assert invented(when=None) == 0 and invented(when=None, unit=None) == 0
    assert invented(when="2026-06-01") == 1 and invented(when=None, unit="g/L") == 1


def test_wrong_patient_detail_spoils_a_perfect_report():
    def record(sex):
        return ClinicalRecord.model_validate({"demographics": {"sex": {"value": sex, "confidence": 0.9}}, "labs": []})

    assert score(record("Female"), record("F")).counts()["perfect_reports"] == (1, 1)
    assert score(record("Female"), record("Male")).counts()["perfect_reports"] == (0, 1)
