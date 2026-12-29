"""API tests for review integrity: audit chain, sign-off, tenancy, confirmation."""

from __future__ import annotations

import csv
import io
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from app import audit, tasks
from app.constants import DEFAULT_ORG_ID
from app.db import SessionLocal
from app.export.builders import _iso_date
from app.models import Document, ExtractionField, Organization
from app.pipeline.fewshot import build_few_shot_block
from app.pipeline.validate_fields import _validate_fv
from app.schemas import FieldValue
from scripts import make_sample_pdf
from tests.conftest import PASSWORD


def _login(api, email):
    r = api.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def admin(api):
    return _login(api, "admin@clinx.test")


@pytest.fixture(scope="module")
def reviewer(api, admin):
    api.post("/auth/users", headers=admin,
             json={"email": "rev@clinx.test", "password": PASSWORD, "role": "reviewer"})
    return _login(api, "rev@clinx.test")


@pytest.fixture(scope="module")
def sample_pdf(tmp_path_factory):
    path = tmp_path_factory.mktemp("pdf") / "sample.pdf"
    make_sample_pdf.build(str(path))
    return path.read_bytes()


@pytest.fixture
def doc(api, reviewer, sample_pdf):
    """A freshly processed document, ready for review (stub mode, no API key)."""
    r = api.post("/documents", headers=reviewer, files={"file": ("s.pdf", sample_pdf, "application/pdf")})
    tasks._run_pipeline(r.json()["id"])
    detail = api.get(f"/documents/{r.json()['id']}", headers=reviewer).json()
    assert detail["status"] == "ready_for_review"
    return detail


def _put(api, doc, headers, corrections=(), validate=False):
    return api.put(f"/documents/{doc['id']}/fields", headers=headers,
                   json={"corrections": list(corrections), "validate": validate})


def _change(field, value="CHANGED"):
    return {"field_id": field["id"], "new_value": value}


def _approve(api, doc, headers):
    return api.post(f"/documents/{doc['id']}/approve", headers=headers)


def _verify(api, admin):
    return api.get("/audit/verify", headers=admin).json()


def _flag(field, confidence=0.3):
    with SessionLocal() as db:
        row = db.get(ExtractionField, field["id"])
        row.confidence, row.review_required, row.correction_required = confidence, True, True
        db.commit()


# --- Audit chain ---


def test_chain_intact_after_several_entries_in_one_request(api, admin, reviewer, doc):
    r = _put(api, doc, reviewer, [_change(f) for f in doc["fields"][:3]], validate=True)
    assert r.status_code == 200
    assert _verify(api, admin)["tampered_entries"] == []


def test_chain_intact_under_concurrent_writers(api, admin):
    def write(n):
        with SessionLocal() as db:
            for _ in range(3):
                audit.record(db, event_type="test.concurrent", organization_id=DEFAULT_ORG_ID, payload={"n": n})
            db.commit()

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(write, range(15)))
    assert _verify(api, admin)["tampered_entries"] == []


def test_chain_verifies_in_any_database_timezone(api, doc):
    with SessionLocal() as db:
        db.execute(text("SET LOCAL TIME ZONE 'Pacific/Auckland'"))
        assert audit.verify_chain(db)["intact"]


def test_chain_still_detects_tampering(api, doc):
    with SessionLocal() as db:
        db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER clinx_audit_append_only"))
        victim = db.execute(text(
            "UPDATE audit_log SET actor = 'mallory' WHERE id = "
            "(SELECT id FROM audit_log ORDER BY created_at LIMIT 1) RETURNING id")).scalar()
        db.expire_all()
        assert audit.verify_chain(db)["tampered_entries"] == [victim]
        db.rollback()


# --- Tenancy ---


def test_few_shot_examples_stay_inside_the_organization(api, reviewer, doc):
    assert _put(api, doc, reviewer, validate=True).status_code == 200
    with SessionLocal() as db:
        db.merge(Organization(id="org-b", name="B", slug="b"))
        db.commit()
        assert build_few_shot_block(db, DEFAULT_ORG_ID, doc["document_type"])[1] >= 1
        assert build_few_shot_block(db, "org-b", doc["document_type"]) == ("", 0)


# --- Four-eyes approval ---


def test_validator_cannot_approve_even_without_corrections(api, admin, doc):
    assert _put(api, doc, admin, validate=True).json()["status"] == "validated"
    assert _approve(api, doc, admin).status_code == 409


def test_different_user_can_approve(api, admin, reviewer, doc):
    _put(api, doc, reviewer, validate=True)
    assert _approve(api, doc, admin).json()["status"] == "approved"


def test_last_corrector_cannot_approve(api, admin, reviewer, doc):
    _put(api, doc, admin, [_change(doc["fields"][0])])
    _put(api, doc, reviewer, validate=True)
    assert _approve(api, doc, admin).status_code == 409


def _while_chain_locked(request, change):
    """Start `request` while another transaction holds the lock, then commit `change`."""
    with ThreadPoolExecutor(1) as pool, SessionLocal() as db:
        audit.lock_chain(db)
        pending = pool.submit(request)
        time.sleep(0.5)  # let the request reach the lock
        change(db)
        db.commit()
        return pending.result(timeout=10)


def test_approval_sees_a_concurrent_validation(api, admin, reviewer, doc):
    _put(api, doc, reviewer, validate=True)
    admin_user = api.get("/auth/me", headers=admin).json()

    def admin_validates(db):
        audit.record(db, event_type="document.validated", organization_id=DEFAULT_ORG_ID,
                     document_id=doc["id"], actor=admin_user["email"], user_id=admin_user["id"])

    assert _while_chain_locked(lambda: _approve(api, doc, admin), admin_validates).status_code == 409


def test_draft_saved_during_validation_reopens_the_document(api, reviewer, doc):
    def validated(db):
        db.get(Document, doc["id"]).status = "validated"

    r = _while_chain_locked(lambda: _put(api, doc, reviewer, [_change(doc["fields"][0])]), validated)
    assert r.json()["status"] == "in_review"


def test_waiting_upload_does_not_block_other_requests(api, reviewer, sample_pdf):
    def upload():
        return api.post("/documents", headers=reviewer, files={"file": ("s.pdf", sample_pdf, "application/pdf")})

    def others_still_served(db):
        other = ThreadPoolExecutor(1).submit(api.get, "/documents", headers=reviewer)
        assert other.result(timeout=5).status_code == 200

    assert _while_chain_locked(upload, others_still_served).status_code == 201


def test_unlock_does_not_undo_a_concurrent_validation(api, reviewer, doc):
    api.post(f"/documents/{doc['id']}/lock", headers=reviewer)

    def validated(db):
        db.get(Document, doc["id"]).status = "validated"

    r = _while_chain_locked(lambda: api.post(f"/documents/{doc['id']}/unlock", headers=reviewer), validated)
    assert r.json()["status"] == "validated"


def test_correction_before_reprocessing_does_not_block_approval(api, admin, reviewer, doc):
    _put(api, doc, admin, [_change(doc["fields"][0])])
    api.post(f"/documents/{doc['id']}/reprocess", headers=reviewer)
    tasks._run_pipeline(doc["id"], reprocess=True)
    assert _put(api, doc, reviewer, validate=True).status_code == 200
    assert _approve(api, doc, admin).status_code == 200


# --- Editing after sign-off ---


def test_editing_an_approved_document_reopens_it(api, admin, reviewer, doc):
    _put(api, doc, reviewer, validate=True)
    _approve(api, doc, admin)

    edited = _put(api, doc, reviewer, [_change(doc["fields"][0])]).json()
    assert edited["status"] == "in_review"
    assert edited["approved_by"] is None
    assert api.get(f"/documents/{doc['id']}/export", headers=reviewer).status_code == 409


def test_validating_an_approved_document_unchanged_keeps_the_approval(api, admin, reviewer, doc):
    _put(api, doc, reviewer, validate=True)
    approved = _approve(api, doc, admin).json()
    again = _put(api, doc, reviewer, validate=True).json()
    assert (again["status"], again["approved_by"]) == ("approved", approved["approved_by"])


def test_cleared_value_is_not_exported_to_csv(api, admin, reviewer, doc):
    field = next(f for f in doc["fields"] if f["value"])
    _put(api, doc, reviewer, [_change(field, None)], validate=True)
    _approve(api, doc, admin)
    body = api.get(f"/documents/{doc['id']}/export?format=csv", headers=reviewer).text
    row = next(r for r in csv.DictReader(io.StringIO(body)) if r["json_path"] == field["json_path"])
    assert (row["value"], row["is_corrected"]) == ("", "True")


def test_editor_of_a_validated_document_cannot_approve_own_change(api, admin, reviewer, doc):
    _put(api, doc, reviewer, validate=True)
    assert _put(api, doc, admin, [_change(doc["fields"][0])]).json()["status"] == "in_review"
    assert _approve(api, doc, admin).status_code == 409


def test_reprocessing_clears_the_approval(api, admin, reviewer, doc):
    _put(api, doc, reviewer, validate=True)
    _approve(api, doc, admin)
    r = api.post(f"/documents/{doc['id']}/reprocess", headers=reviewer)
    assert r.json()["approved_by"] is None


def test_cannot_edit_or_validate_while_reprocessing(api, reviewer, doc):
    api.post(f"/documents/{doc['id']}/reprocess", headers=reviewer)
    assert _put(api, doc, reviewer, validate=True).status_code == 409


# --- Confirming low-confidence values ---


def test_low_confidence_value_can_be_confirmed_unchanged(api, reviewer, doc):
    field = doc["fields"][0]
    _flag(field)
    same = _change(field, field["value"])
    assert _put(api, doc, reviewer, [same], validate=True).status_code == 422

    r = _put(api, doc, reviewer, [{**same, "confirmed": True}], validate=True)
    assert r.status_code == 200, r.text
    after = next(f for f in r.json()["fields"] if f["id"] == field["id"])
    assert after["value"] == field["value"] and not after["is_corrected"]
    events = [e["event_type"] for e in api.get(f"/documents/{doc['id']}/audit", headers=reviewer).json()]
    assert "field.confirmed" in events


def test_confirmation_survives_saving_a_draft(api, reviewer, doc):
    field = doc["fields"][0]
    _flag(field)
    _put(api, doc, reviewer, [{**_change(field, field["value"]), "confirmed": True}])
    assert _put(api, doc, reviewer, validate=True).status_code == 200


# --- Dates ---


@pytest.mark.parametrize("value", [
    "1968-03-14", "14/03/1968", "14.03.1968", "14 Mar 1968", "14-Mar-1968",
    "14 March 1968", "14th March 1968", "March 14, 1968", "14MAR1968", "14-Mar-68", "19680314",
])
def test_common_date_formats_are_kept(value):
    out = _validate_fv(FieldValue(value=value, confidence=0.95), is_date=True)
    assert (out.value, out.confidence) == (value, 0.95)


@pytest.mark.parametrize("value", ["1968, 14 March", "March 1968", "1968-03-14T00:00:00"])
def test_unknown_date_format_is_flagged_not_dropped(value):
    out = _validate_fv(FieldValue(value=value, confidence=1.0), is_date=True)
    assert out.value == value and out.confidence < 0.7


@pytest.mark.parametrize("value,expected", [
    ("1968-03-14", "1968-03-14"), ("14 March 1968", "1968-03-14"), ("March 14, 1968", "1968-03-14"),
    ("14MAR1968", "1968-03-14"), ("19680314", "1968-03-14"), ("14/03/1968", "1968-03-14"),
    ("03/04/1968", None), ("14-Mar-68", None), ("March 1968", None),
])
def test_fhir_birth_date_is_iso_or_omitted(value, expected):
    assert _iso_date(value) == expected


def test_narrative_timing_is_still_not_a_date():
    assert _validate_fv(FieldValue(value="day 1", confidence=0.9), is_date=True).value is None
