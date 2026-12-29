"""Rows a reviewer adds, and the record of which model answered at what cost."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import create_engine, inspect, text

from app import tasks
from app.db import SessionLocal
from app.migrations import run_migrations
from app.pipeline.providers import registry
from app.pipeline.providers.completion import Completion, cost_usd
from app.pipeline.providers.router import AllProvidersFailed, AttemptInfo, ModelRouter, ProviderChoice
from tests.test_api import _approve, _login, _put, _verify, admin, doc, reviewer, sample_pdf  # noqa: F401
from tests.conftest import PASSWORD

POTASSIUM = {"kind": "lab", "name": "Potassium", "value": "4.1", "unit": "mmol/L", "reference_range": "3.5-5.2",
             "date": "2026-06-01", "source_page": 1}


def _add(api, doc, headers, **row):  # noqa: F811
    return api.post(f"/documents/{doc['id']}/rows", headers=headers, json=row)


def _manual(detail):
    return {f["json_path"].split("].")[-1]: f for f in detail["fields"] if f["is_manual"]}


# --- Adding a missed row ---


def test_reviewer_can_add_a_missed_lab(api, admin, reviewer, doc):  # noqa: F811
    labs = {f["json_path"].split(".")[0] for f in doc["fields"] if f["json_path"].startswith("labs")}
    r = _add(api, doc, reviewer, **POTASSIUM)
    assert r.status_code == 201, r.text
    added = _manual(r.json())
    assert added["test_name"]["json_path"] == f"labs[{len(labs)}].test_name"
    assert added["value"]["corrected_value"] == "4.1" and added["value"]["value"] is None
    assert not added["value"]["review_required"]

    assert _put(api, doc, reviewer, validate=True).status_code == 200
    assert _approve(api, doc, admin).status_code == 200
    record = api.get(f"/documents/{doc['id']}/export?format=json", headers=reviewer).json()["record"]
    assert record["labs"][-1]["test_name"]["value"] == "Potassium"
    fhir = api.get(f"/documents/{doc['id']}/export?format=fhir", headers=reviewer).json()
    assert fhir["entry"][-1]["resource"]["valueQuantity"] == {"value": 4.1, "unit": "mmol/L"}
    assert _verify(api, admin)["intact"] is True


def test_added_row_counts_as_a_miss(api, reviewer, doc):  # noqa: F811
    def missing():
        return api.get("/metrics/accuracy", headers=reviewer).json()["overall"]["missing"]

    def missed():
        return sum(g["missed_fields"] for g in api.get("/metrics/extraction-quality", headers=reviewer).json()["groups"])

    before, missed_before = missing(), missed()
    _add(api, doc, reviewer, **POTASSIUM)
    _put(api, doc, reviewer, validate=True)
    assert (missing() - before, missed() - missed_before) == (5, 5)


def test_adding_a_row_reopens_an_approved_document(api, admin, reviewer, doc):  # noqa: F811
    _put(api, doc, reviewer, validate=True)
    _approve(api, doc, admin)
    r = _add(api, doc, reviewer, **POTASSIUM).json()
    assert (r["status"], r["approved_by"]) == ("in_review", None)
    events = [e["event_type"] for e in api.get(f"/documents/{doc['id']}/audit", headers=reviewer).json()]
    assert "row.added" in events and "document.reopened" in events


def test_whoever_added_a_row_cannot_approve_it(api, admin, reviewer, doc):  # noqa: F811
    _add(api, doc, admin, **POTASSIUM)
    _put(api, doc, reviewer, validate=True)
    assert _approve(api, doc, admin).status_code == 409


def test_a_row_added_by_mistake_can_be_cleared(api, admin, reviewer, doc):  # noqa: F811
    added = _manual(_add(api, doc, reviewer, **POTASSIUM).json())
    _put(api, doc, reviewer, [{"field_id": f["id"], "new_value": None} for f in added.values()], validate=True)
    _approve(api, doc, admin)
    record = api.get(f"/documents/{doc['id']}/export?format=json", headers=reviewer).json()["record"]
    assert "Potassium" not in json.dumps(record)


def _lose_a_value(doc):  # noqa: F811
    """What the pipeline saves when the number of a result was lost on a scan."""
    field = next(f for f in doc["fields"] if f["json_path"] == "labs[0].value")
    with SessionLocal() as db:
        db.execute(text("UPDATE extraction_fields SET value = NULL, corrected_value = NULL, confidence = 0, review_required = true, "
                        "correction_required = true, issues = '[\"no_value\"]' WHERE id = :id"), {"id": field["id"]})
        db.commit()
    return field


def test_a_lost_value_is_typed_into_its_own_row(api, admin, reviewer, doc):  # noqa: F811
    field, labs = _lose_a_value(doc), len({f["json_path"].split(".")[0] for f in doc["fields"] if f["json_path"].startswith("labs")})
    before = api.get("/metrics/extraction-quality", headers=reviewer).json()["groups"]
    refused = _put(api, doc, reviewer, validate=True)
    assert refused.status_code == 422 and "No value was read" in refused.json()["detail"]["blockers"][0]["reason"]
    assert _put(api, doc, reviewer, [{"field_id": field["id"], "new_value": "11.5"}], validate=True).status_code == 200
    after = api.get("/metrics/extraction-quality", headers=reviewer).json()["groups"]
    assert sum(g["missed_fields"] for g in after) - sum(g["missed_fields"] for g in before) == 1
    _approve(api, doc, admin)
    record = api.get(f"/documents/{doc['id']}/export?format=json", headers=reviewer).json()["record"]
    assert len(record["labs"]) == labs and record["labs"][0]["value"]["value"] == "11.5"


def test_a_reviewer_can_confirm_there_is_no_value(api, reviewer, doc):  # noqa: F811
    field = _lose_a_value(doc)
    r = _put(api, doc, reviewer, [{"field_id": field["id"], "new_value": None, "confirmed": True}], validate=True)
    assert r.status_code == 200 and r.json()["status"] == "validated"


def test_a_blank_does_not_count_as_a_value(api, reviewer, doc):  # noqa: F811
    field = _lose_a_value(doc)
    for blank in (" ", ""):
        assert _put(api, doc, reviewer, [{"field_id": field["id"], "new_value": blank}], validate=True).status_code == 422


def test_a_value_typed_into_the_wrong_row_can_be_taken_out(api, reviewer, doc):  # noqa: F811
    field = _lose_a_value(doc)
    _put(api, doc, reviewer, [{"field_id": field["id"], "new_value": "11.5"}])
    cleared = {"field_id": field["id"], "new_value": None}
    assert _put(api, doc, reviewer, [cleared], validate=True).status_code == 422
    r = _put(api, doc, reviewer, [{**cleared, "confirmed": True}], validate=True)
    assert r.status_code == 200
    saved = next(f for f in r.json()["fields"] if f["id"] == field["id"])
    assert (saved["corrected_value"], saved["is_corrected"]) == (None, False)


def test_missing_patient_detail_can_be_added_once(api, reviewer, doc):  # noqa: F811
    present = next(f for f in doc["fields"] if f["json_path"].startswith("demographics."))
    name = present["json_path"].split(".")[1]
    assert _add(api, doc, reviewer, kind="demographic", name=name, value="x").status_code == 409
    with SessionLocal() as db:
        db.execute(text("DELETE FROM extraction_fields WHERE id = :id"), {"id": present["id"]})
        db.commit()
    assert _add(api, doc, reviewer, kind="demographic", name=name, value="x").status_code == 201


@pytest.mark.parametrize("change", [
    {"value": "  "}, {"name": ""}, {"kind": "allergy"}, {"source_page": 99}, {"kind": "vital"},
    {"kind": "demographic"}, {"confidence": 1.0},
])
def test_invalid_rows_are_refused(api, reviewer, doc, change):  # noqa: F811
    assert _add(api, doc, reviewer, **{**POTASSIUM, **change}).status_code == 422


def test_row_needs_write_access_the_lock_and_a_finished_document(api, admin, reviewer, doc):  # noqa: F811
    api.post("/auth/users", headers=admin, json={"email": "view@clinx.test", "password": PASSWORD, "role": "viewer"})
    assert _add(api, doc, _login(api, "view@clinx.test"), **POTASSIUM).status_code == 403
    api.post(f"/documents/{doc['id']}/lock", headers=admin)
    assert _add(api, doc, reviewer, **POTASSIUM).status_code == 409
    api.post(f"/documents/{doc['id']}/unlock", headers=admin)
    api.post(f"/documents/{doc['id']}/reprocess", headers=reviewer)
    assert _add(api, doc, reviewer, **POTASSIUM).status_code == 409


# --- Which model answered, and what it cost ---


def _anthropic_reply(monkeypatch, **fields):
    import anthropic

    from app.config import get_settings

    resp = NS(content=[NS(type="text", text="{}")], stop_reason="end_turn", **fields)
    create = NS(create=lambda **kw: resp)
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: NS(messages=create, beta=NS(messages=create)))
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test")


def test_fallback_model_is_recorded_and_both_attempts_are_billed(monkeypatch):
    _anthropic_reply(monkeypatch, model="claude-opus-4-8", usage=NS(input_tokens=412, output_tokens=264, iterations=[
        NS(type="message", model="claude-opus-5-5", input_tokens=535, output_tokens=10),
        NS(type="fallback_message", model="claude-opus-4-8", input_tokens=412, output_tokens=264),
    ]))
    seen: list[AttemptInfo] = []
    router = ModelRouter([ProviderChoice("anthropic", "claude-opus-5-5")], on_attempt=seen.append)
    router.extract("x")
    assert router.model_label() == "anthropic:claude-opus-4-8"
    assert (seen[0].model, seen[0].answered_model) == ("claude-opus-5-5", "claude-opus-4-8")
    assert (seen[0].input_tokens, seen[0].output_tokens) == (947, 274)
    assert seen[0].cost_usd == pytest.approx((535 * 4 + 10 * 20 + 412 * 5 + 264 * 25) / 1e6)


def test_every_model_that_answered_is_named(monkeypatch):
    models = iter(["claude-opus-5-5", "claude-opus-4-8", "claude-opus-5-5"])
    monkeypatch.setattr(registry, "call_provider", lambda p, m, c: Completion("{}", next(models)))
    router = ModelRouter([ProviderChoice("anthropic", "claude-opus-5-5")])
    for _ in range(3):
        router.extract("x")
    assert router.model_label() == "anthropic:claude-opus-5-5 + anthropic:claude-opus-4-8"


def test_unknown_price_is_unknown_not_free():
    assert cost_usd("some-new-model", 1000, 1000) is None
    assert cost_usd("claude-opus-55", 1000, 1000) is None
    assert cost_usd("claude-haiku-5-5", 1_000, 0) == pytest.approx(0.0001)
    assert cost_usd("claude-haiku-5-5-20261001", 200_000, 0) == pytest.approx(0.1)


@pytest.fixture
def live_provider(monkeypatch):
    """The worker with a fake provider instead of the stub, so runs are recorded as in production."""
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_stub", False)
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    monkeypatch.setattr(settings, "anthropic_model", "claude-opus-5-5")
    monkeypatch.setattr(settings, "llm_model", "")

    def answer(reply):
        monkeypatch.setattr(registry, "call_provider", reply)

    return answer


def test_run_is_stored_per_document(api, reviewer, doc, live_provider):  # noqa: F811
    live_provider(lambda p, m, c: Completion('{"demographics": {}, "vitals": [], "labs": []}', "claude-opus-4-8",
                                             [("claude-opus-4-8", 1000, 100)]))
    tasks._run_pipeline(doc["id"], reprocess=True)
    detail = api.get(f"/documents/{doc['id']}", headers=reviewer).json()
    run = detail["run"]
    assert detail["model"] == "anthropic:claude-opus-5-5"
    assert detail["model_version"] == "anthropic:claude-opus-4-8"
    assert run["answered_by"] == ["claude-opus-4-8"]
    calls = run["llm_calls"]
    assert calls >= 1 and run["input_tokens"] == 1000 * calls and run["output_tokens"] == 100 * calls
    assert run["cost_usd"] == pytest.approx(calls * 0.0075)
    assert run["llm_latency_ms"] >= 0


def test_failed_run_still_records_what_it_spent(api, reviewer, doc, live_provider):  # noqa: F811
    calls = iter([Completion("not json", "claude-opus-5-5", [("claude-opus-5-5", 1000, 100)])])

    def reply(p, m, c):
        try:
            return next(calls)
        except StopIteration:
            raise ValueError("provider down") from None

    live_provider(reply)
    with pytest.raises(AllProvidersFailed):
        tasks._run_pipeline(doc["id"], reprocess=True)
    entries = api.get(f"/documents/{doc['id']}/audit", headers=reviewer).json()
    failed = next(e for e in entries if e["event_type"] == "processing.failed")
    assert failed["payload"]["cost_usd"] == pytest.approx(0.006)


def test_unreadable_section_reaches_the_reviewer(api, reviewer, doc, live_provider):  # noqa: F811
    live_provider(lambda p, m, c: Completion("not json", m, [(m, 10, 1)]))
    tasks._run_pipeline(doc["id"], reprocess=True)
    warnings = api.get(f"/documents/{doc['id']}", headers=reviewer).json()["warnings"]
    assert len(warnings) == 3 and all("could not be read" in w for w in warnings)


def test_reviewer_sees_why_a_value_is_blocked(api, reviewer, doc, live_provider):  # noqa: F811
    bad = {"value": "19.9", "confidence": 0.99, "source_page": 1, "source_text": "Haemoglobin: 13.2"}
    name = {**bad, "value": "Haemoglobin"}
    live_provider(lambda p, m, c: Completion(json.dumps({"labs": [{"test_name": name, "value": bad}]}), m))
    tasks._run_pipeline(doc["id"], reprocess=True)
    detail = api.get(f"/documents/{doc['id']}", headers=reviewer).json()
    field = next(f for f in detail["fields"] if f["json_path"] == "labs[0].value")
    assert field["issues"] and field["correction_required"]
    r = _put(api, detail, reviewer, validate=True)
    assert r.status_code == 422
    assert any(field["issues"][0] in b["reason"] for b in r.json()["detail"]["blockers"])
    ok = _put(api, detail, reviewer, [{"field_id": field["id"], "new_value": "19.9", "confirmed": True}], validate=True)
    assert ok.status_code == 200


# --- Migration ---


def test_v3_database_upgrades_and_keeps_its_rows(api, reviewer, doc):  # noqa: F811
    """Undo v4 to v6 in a scratch schema copy, then migrate it: old rows survive with safe defaults."""
    from app import db as app_db

    url = app_db.engine.url
    with app_db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("DROP DATABASE IF EXISTS v3"))
        conn.execute(text("CREATE DATABASE v3"))
    old = create_engine(url.set(database="v3"))
    try:
        from app.db import Base

        Base.metadata.create_all(old)
        with old.begin() as conn:
            conn.execute(text("DROP TABLE code_mappings, result_codes, code_entries, code_sets"))
            for table, columns in {
                "extraction_fields": ["issues", "is_manual", "boxes", "decision"],
                "extractions": ["warnings", "llm_calls", "input_tokens", "output_tokens", "cost_usd", "llm_latency_ms"],
            }.items():
                for column in columns:
                    conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
            conn.execute(text("INSERT INTO schema_version (id, version, applied_at) VALUES (1, 3, now()) "
                              "ON CONFLICT (id) DO UPDATE SET version = 3"))
            conn.execute(text(
                "INSERT INTO documents (id, organization_id, filename, object_key, content_type, status, page_count,"
                " created_at, updated_at) VALUES ('d', 'o', 'f', 'k', 'application/pdf', 'validated', 1, now(), now())"))
            conn.execute(text(
                "INSERT INTO extractions (id, organization_id, document_id, model, model_version, prompt_version,"
                " extraction_schema_version, document_type, extraction_method, raw_text, structured_json, created_at)"
                " VALUES ('e', 'o', 'd', 'm', 'm', 'v2.2', '1.0', 'lab_report', 'text', 't', '{}', now())"))
            conn.execute(text(
                "INSERT INTO extraction_fields (id, extraction_id, json_path, label, value, confidence,"
                " review_required, correction_required, is_corrected)"
                " VALUES ('f', 'e', 'labs[0].value', 'l', '13.2', 0.9, false, false, false)"))
        assert run_migrations(old) == 6
        assert run_migrations(old) == 6  # safe to run again
        with old.connect() as conn:
            assert conn.execute(text("SELECT value, issues, is_manual FROM extraction_fields")).one() == ("13.2", [], False)
            assert conn.execute(text("SELECT warnings, llm_calls, cost_usd FROM extractions")).one() == ([], [], None)
            for table in ("code_sets", "code_entries", "result_codes", "code_mappings"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
        assert "cost_usd" in {c["name"] for c in inspect(old).get_columns("extractions")}
    finally:
        old.dispose()
