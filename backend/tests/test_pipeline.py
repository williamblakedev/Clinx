"""Offline tests: run from backend/ with `LLM_STUB=true python -m pytest -q` (no Docker, DB or API key)."""

from __future__ import annotations

import os
import random

os.environ.setdefault("LLM_STUB", "true")

import pytest  # noqa: E402

from app.config import Settings  # noqa: E402
from app.pipeline.classify import classify_document  # noqa: E402
from app.pipeline.extract import extract_text  # noqa: E402
from app.pipeline.flatten import flatten  # noqa: E402
from app.pipeline.llm import extract_clinical_record  # noqa: E402
from app.pipeline.providers.stub_provider import call_stub  # noqa: E402
from scripts import make_sample_pdf, synthetic_eval  # noqa: E402


@pytest.fixture(scope="module")
def sample_fields(tmp_path_factory):
    pdf = tmp_path_factory.mktemp("pdf") / "sample.pdf"
    make_sample_pdf.build(str(pdf))
    text = extract_text(pdf.read_bytes()).full_text
    dtype = classify_document(text)
    record, model, _, _ = extract_clinical_record(text, str(getattr(dtype, "value", dtype)))
    assert model == "stub"
    return {f.json_path: f.value for f in flatten(record)}


def test_sample_pdf_end_to_end(sample_fields):
    assert sample_fields["demographics.subject_id"] == "SUBJ-0042"
    assert sample_fields["demographics.age"] == "57"
    assert sample_fields["vitals[0].value"] == "138/86"


def test_british_spelling_haemoglobin_does_not_crash(sample_fields):
    # Regression: `haemoglobin|hemoglobin\s*...` matched a bare "Haemoglobin" with no capture group.
    assert sample_fields["labs[0].test_name"] == "Haemoglobin"
    assert sample_fields["labs[0].value"] == "13.2"


@pytest.mark.parametrize("label", ["Haemoglobin", "Hemoglobin"])
def test_stub_haemoglobin_spellings(label):
    out = call_stub(f"{label}: 11.9 g/dL", "lab_report", "labs")
    assert '"11.9"' in out


def test_placeholder_jwt_secret_is_replaced():
    placeholder = "change-me-please-set-a-long-random-secret"
    s = Settings(jwt_secret=placeholder)
    assert s.jwt_secret != placeholder and len(s.jwt_secret) >= 32
    assert Settings(jwt_secret="short").jwt_secret != "short"
    strong = "x" * 48
    assert Settings(jwt_secret=strong).jwt_secret == strong


def test_synthetic_scorer():
    assert synthetic_eval.correct("sex", "Female", "F")
    assert synthetic_eval.correct("bp", "138/86", "138 / 86")
    assert synthetic_eval.correct("date_of_birth", "1968-03-14", "1968/03/14")
    assert synthetic_eval.correct("haemoglobin", "13.2", "13.2 g/dL")
    assert not synthetic_eval.correct("haemoglobin", "13.2", "13.0")
    assert not synthetic_eval.correct("age", "57", None)


def test_synthetic_cases_render(tmp_path):
    rng = random.Random(1)
    for layout in synthetic_eval.LAYOUTS:
        case = synthetic_eval.make_case(rng, layout)
        pdf = tmp_path / f"{layout}.pdf"
        synthetic_eval.render(case, str(pdf))
        text = extract_text(pdf.read_bytes()).full_text
        assert case["truth"]["subject_id"] in text


def test_scorer_absent_and_alternative_truths():
    # Absent field: only an empty answer is right (a guessed DOB is a hallucination).
    assert synthetic_eval.correct("date_of_birth", None, None)
    assert synthetic_eval.correct("date_of_birth", None, "null")
    assert not synthetic_eval.correct("date_of_birth", None, "1970-01-01")
    # Hb written as 132 g/L: either the value as written or its g/dL conversion is right.
    assert synthetic_eval.correct("haemoglobin", ["132", "13.2"], "13.2")
    assert synthetic_eval.correct("haemoglobin", ["132", "13.2"], "132 g/L")
    assert not synthetic_eval.correct("haemoglobin", ["132", "13.2"], "1.32")
    assert synthetic_eval.correct("date_of_birth", "1968-03-14", "14 Mar 1968")


def test_predicted_prefers_current_visit_and_skips_hba1c():
    from app.schemas import ClinicalRecord, FieldValue, Lab

    fv = lambda v: FieldValue(value=v)
    rec = ClinicalRecord(labs=[
        Lab(test_name=fv("HbA1c"), value=fv("7.1"), date=fv("2026-06-01")),
        Lab(test_name=fv("Haemoglobin"), value=fv("11.0"), date=fv("2025-10-01")),
        Lab(test_name=fv("Haemoglobin"), value=fv("13.2"), date=fv("2026-06-01")),
    ])
    assert synthetic_eval.predicted(rec, "2026-06-01")["haemoglobin"] == "13.2"


@pytest.mark.parametrize("variant", ["multipage", "distractors", "units_dates", "missing"])
def test_hard_cases_render_text(tmp_path, variant):
    from scripts import synthetic_hard

    case = synthetic_hard.make_hard_case(random.Random(2), variant, "Female")
    pdf = tmp_path / f"{variant}.pdf"
    synthetic_hard.render_hard(case, str(pdf))
    text = extract_text(pdf.read_bytes()).full_text
    assert case["truth"]["subject_id"] in text
    if variant == "missing":
        assert "DOB" not in text


class _FakeResp:
    def __init__(self, text, stop_reason="end_turn"):
        self.content = [type("B", (), {"type": "text", "text": text})()]
        self.stop_reason = stop_reason
        self.usage = type("U", (), {"input_tokens": 1, "output_tokens": 1})()


def _fake_client(monkeypatch, reply, sent):
    import anthropic

    class Msgs:
        def create(self, **kw):
            sent.append(kw)
            return reply(kw)

    class Client:
        def __init__(self, **kw):
            self.messages = Msgs()
            self.beta = type("Beta", (), {"messages": Msgs()})()

    monkeypatch.setattr(anthropic, "Anthropic", Client)


def test_refused_section_degrades_to_empty_not_whole_document(monkeypatch):
    """A refusal on one section must not fail the document (regression from the SDK upgrade review)."""
    from app.config import get_settings
    from app.pipeline import llm
    from app.pipeline.providers.router import ModelRouter, ProviderChoice

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_stub", False)
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    sent = []

    from app.pipeline.prompts.templates import SCHEMA_DEMO, SCHEMA_LABS, SCHEMA_VITALS

    doc = "Subject ID: S-1\nAge: 40\nBlood Pressure: 120/80\nHaemoglobin: 13.0 g/dL"
    refused = []

    def reply(kw):
        prompt = kw["messages"][0]["content"]
        if SCHEMA_LABS in prompt:
            refused.append(1)
            return _FakeResp('{"labs": [{"test_name"', "refusal")  # partial JSON must never be parsed
        section = "demographics" if SCHEMA_DEMO in prompt else "vitals" if SCHEMA_VITALS in prompt else "full"
        return _FakeResp(call_stub(doc, "lab_report", section))

    _fake_client(monkeypatch, reply, sent)
    router = ModelRouter([ProviderChoice("anthropic", "claude-haiku-5-5")], max_retries=0)
    record = llm._extract_sections_for_text(router, doc, "lab_report")
    assert refused, "the labs section was never requested"
    assert record.demographics.subject_id.value == "S-1"
    assert record.vitals and record.vitals[0].value.value == "120/80"
    assert record.labs == []
    assert sent and all(k["output_config"] == {"effort": settings.anthropic_effort} for k in sent)


def test_older_model_override_gets_original_request_shape(monkeypatch):
    from app.config import get_settings
    from app.pipeline.providers import anthropic_provider

    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test")
    sent = []
    _fake_client(monkeypatch, lambda kw: _FakeResp("{}"), sent)
    anthropic_provider.call_anthropic("x", "claude-3-5-sonnet-latest")
    anthropic_provider.call_anthropic("x", "claude-haiku-5-5")
    assert sent[0]["max_tokens"] == 4096 and "output_config" not in sent[0]
    assert sent[1]["max_tokens"] == 16000 and "output_config" in sent[1]


def test_invalid_effort_rejected_at_startup():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(anthropic_effort="lowest")
