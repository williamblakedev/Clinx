"""An AI assistant's login can suggest a lab code. It can't do, or see, anything else."""

from __future__ import annotations

import json

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select

from app import main
from app.auth.security import hash_password
from app.db import SessionLocal
from app.models import Organization, ResultCode, User
from tests.conftest import PASSWORD
from tests.test_coding import add, admin, code_of, decide, document, login, release  # noqa: F401  (fixtures)

ALLOWED = {("POST", "/auth/login"), ("GET", "/health")}
ROUTES = sorted((m, r.path) for r in main.app.routes if isinstance(r, APIRoute) for m in r.methods)


@pytest.fixture(scope="module")
def helper(api, admin):  # noqa: F811
    r = api.post("/auth/users", headers=admin, json={"email": "ai@clinx.test", "password": PASSWORD, "role": "assistant"})
    assert r.status_code in (201, 409), r.text
    return login(api, "ai@clinx.test")


@pytest.fixture()
def undecided(api, admin, document):  # noqa: F811
    return document, add(api, admin, document, "Sodium", "140", "mmol/L")["row_path"]


def propose(api, headers, doc, row, code="2951-2", **more):
    return api.post(f"/assistant/documents/{doc}/proposals", headers=headers,
                    json={"row_path": row, "code": code, "reason": "Serum sodium in mmol/L", **more})


@pytest.mark.parametrize(("method", "path"), [r for r in ROUTES if r not in ALLOWED and not r[1].startswith("/assistant")])
def test_every_other_route_refuses_it(api, helper, undecided, method, path):
    doc, row = undecided
    url = path.replace("{document_id}", doc).replace("{page}", "1").replace("{user_id}", "x").replace("{mapping_id}", "x")
    body = {"row_path": row, "action": "approve", "code": "2951-2"} if path.endswith("/codes") and method == "PUT" else None
    r = api.request(method, url, headers=helper, json=body)
    assert r.status_code == 403, f"{method} {path} returned {r.status_code}: {r.text[:200]}"


def test_people_cannot_use_its_routes(api, admin, undecided):  # noqa: F811
    assert api.get("/assistant/queue", headers=admin).status_code == 403
    assert propose(api, admin, *undecided).status_code == 403


def test_a_proposal_waits_for_a_person(api, admin, helper, undecided):  # noqa: F811
    doc, row = undecided
    assert doc in [d["document_id"] for d in api.get("/assistant/queue", headers=helper).json()]
    r = propose(api, helper, doc, row)
    assert r.status_code == 200, r.text
    detail = api.get(f"/documents/{doc}", headers=admin).json()
    code = code_of(detail, row)
    assert (code["status"], code["source"], code["code"]) == ("suggested", "assistant", "2951-2")
    trail = api.get(f"/documents/{doc}/audit", headers=admin).json()
    assert ("code.proposed", "ai@clinx.test") in [(e["event_type"], e["actor"]) for e in trail]
    # A person approves it, and after that the assistant can't touch it.
    approved = decide(api, admin, doc, row, seen_code="2951-2", remember=False)
    assert approved.status_code == 200, approved.text
    assert propose(api, helper, doc, row).status_code == 409


def test_a_rejected_code_cannot_be_proposed_again(api, admin, helper, undecided):  # noqa: F811
    doc, row = undecided
    assert propose(api, helper, doc, row).status_code == 200
    assert decide(api, admin, doc, row, "reject", seen_code="2951-2").status_code == 200
    assert propose(api, helper, doc, row).status_code == 409


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_a_reviewer_never_decides_on_a_code_they_did_not_see(api, admin, helper, undecided, action):  # noqa: F811
    doc, row = undecided
    assert propose(api, helper, doc, row).status_code == 200  # on the reviewer's screen
    assert propose(api, helper, doc, row, "2955-3").status_code == 200  # swapped before they click
    for seen in ({"seen_code": "2951-2"}, {}):
        assert decide(api, admin, doc, row, action, **seen).status_code == 409
    code = code_of(api.get(f"/documents/{doc}", headers=admin).json(), row)
    assert (code["status"], code["code"]) == ("suggested", "2955-3")
    assert decide(api, admin, doc, row, action, seen_code="2955-3", remember=False).status_code == 200


def test_proposals_keep_the_candidates_search_found(api, admin, helper, undecided):  # noqa: F811
    doc, row = undecided
    with SessionLocal() as db:  # as if search had found only one, so both proposals are new
        target = db.scalar(select(ResultCode).where(ResultCode.document_id == doc, ResultCode.row_path == row))
        kept = target.candidates = [{"code": "9-9", "name": "Found by search", "units": "", "specimen": ""}]
        db.commit()
    for code in ("2951-2", "2955-3"):
        got = propose(api, helper, doc, row, code).json()["candidates"]
        assert [c["code"] for c in got] == [kept[0]["code"], code]


def test_a_colleagues_earlier_approval_is_not_replaced(api, helper, undecided):
    doc, row = undecided
    with SessionLocal() as db:
        target = db.scalar(select(ResultCode).where(ResultCode.document_id == doc, ResultCode.row_path == row))
        target.source, target.status = "memory", "suggested"
        db.commit()
    assert propose(api, helper, doc, row).status_code == 409


def test_bad_proposals_are_refused(api, admin, helper, undecided):  # noqa: F811
    doc, row = undecided
    assert propose(api, helper, doc, row, "2345-7").status_code == 422  # glucose in mg/dL: the unit doesn't fit
    assert propose(api, helper, doc, row, "0000-0").status_code == 422
    assert propose(api, helper, doc, "labs[999]").status_code == 404
    assert propose(api, helper, doc, row, override=True).status_code == 422
    assert propose(api, helper, doc, row, reason="x" * 301).status_code == 422
    assert api.post(f"/documents/{doc}/lock", headers=admin).status_code == 200
    assert propose(api, helper, doc, row).status_code == 409


def test_it_sees_no_patient_details_values_or_filenames(api, admin, helper, undecided):  # noqa: F811
    doc, row = undecided
    detail = api.get(f"/documents/{doc}", headers=admin).json()
    seen = api.get(f"/assistant/documents/{doc}/codes", headers=helper).json()
    assert [c["row_path"] for c in seen] == [c["row_path"] for c in detail["codes"]]
    assert not any({"value", "converted_value", "evidence"} & c.keys() for c in seen)
    text = json.dumps([seen, api.get("/assistant/queue", headers=helper).json()])
    private = [f["value"] for f in detail["fields"] if f["json_path"].startswith("demographics") and len(f["value"] or "") > 3]
    assert private and not [p for p in [*private, detail["filename"]] if p in text]


def test_it_stays_inside_its_organization(api, helper, undecided):
    doc, row = undecided
    with SessionLocal() as db:
        if not db.get(Organization, "org-other-ai"):
            db.add(Organization(id="org-other-ai", name="Other", slug="org-other-ai"))
            db.flush()
            db.add(User(organization_id="org-other-ai", email="ai@other.test", hashed_password=hash_password(PASSWORD), role="assistant"))
            db.commit()
    other = login(api, "ai@other.test")
    assert api.get("/assistant/queue", headers=other).json() == []
    assert api.get(f"/assistant/documents/{doc}/codes", headers=other).status_code == 404
    assert propose(api, other, doc, row).status_code == 404
