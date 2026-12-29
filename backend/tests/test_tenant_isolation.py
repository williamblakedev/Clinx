"""One organization must never reach another's data over HTTP.

The document routes are discovered from the app, so a new `/documents/{document_id}/...`
endpoint is covered as soon as it exists. If it needs a request body, add one to BODIES.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from app import main, tasks
from app.auth.security import hash_password
from app.db import SessionLocal
from app.models import Organization, User
from scripts import make_sample_pdf
from tests.conftest import PASSWORD

OUTSIDER_ORG = "org-outsider"
BODIES = {
    "/documents/{document_id}/assign": {"assigned_to": "someone"},
    "/documents/{document_id}/rows": {"kind": "lab", "name": "Potassium", "value": "4.1"},
    "/documents/{document_id}/codes": {"row_path": "labs[0]", "action": "reject"},
    "/documents/{document_id}/fields": {"corrections": [], "validate": True},
    "/assistant/documents/{document_id}/proposals": {"row_path": "labs[0]", "code": "718-7", "reason": "x"},
}
DOCUMENT_ROUTES = sorted(
    (method, route.path)
    for route in main.app.routes
    if isinstance(route, APIRoute) and "{document_id}" in route.path
    for method in route.methods
)


def _login(api, email):
    r = api.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def owner(api):
    return _login(api, "admin@clinx.test")


@pytest.fixture(scope="module")
def outsider(api):
    """An admin of a different organization: the strongest role that must still see nothing."""
    with SessionLocal() as db:
        db.add(Organization(id=OUTSIDER_ORG, name="Outsider", slug=OUTSIDER_ORG))
        db.flush()
        db.add(User(organization_id=OUTSIDER_ORG, email="admin@outsider.test",
                    hashed_password=hash_password(PASSWORD), role="admin"))
        db.add(User(organization_id=OUTSIDER_ORG, email="ai@outsider.test",
                    hashed_password=hash_password(PASSWORD), role="assistant"))
        db.commit()
    return _login(api, "admin@outsider.test")


@pytest.fixture(scope="module")
def document(api, owner, tmp_path_factory):
    path = tmp_path_factory.mktemp("pdf") / "sample.pdf"
    make_sample_pdf.build(str(path))
    r = api.post("/documents", headers=owner, files={"file": ("s.pdf", path.read_bytes(), "application/pdf")})
    tasks._run_pipeline(r.json()["id"])
    return api.get(f"/documents/{r.json()['id']}", headers=owner).json()


def test_document_routes_were_found():
    assert len(DOCUMENT_ROUTES) >= 11


@pytest.mark.parametrize(("method", "path"), DOCUMENT_ROUTES)
def test_other_organization_gets_404(api, owner, outsider, document, method, path):
    # The assistant routes are only open to an assistant, so its login is the one that must see nothing there.
    headers = _login(api, "ai@outsider.test") if path.startswith("/assistant") else outsider
    r = api.request(method, path.format(document_id=document["id"], page=1), headers=headers, json=BODIES.get(path))
    assert r.status_code == 404, f"{method} {path} returned {r.status_code}"
    assert api.get(f"/documents/{document['id']}", headers=owner).json() == document


@pytest.mark.parametrize("path", ["/documents", "/documents/queue"])
def test_lists_show_only_own_documents(api, owner, outsider, document, path):
    assert document["id"] in [d["id"] for d in api.get(path, headers=owner).json()]
    assert api.get(path, headers=outsider).json() == []


def test_users_are_invisible_and_uneditable_across_organizations(api, owner, outsider):
    owner_id = api.get("/auth/me", headers=owner).json()["id"]
    listed = api.get("/auth/users", headers=outsider).json()
    assert [u["email"] for u in listed] == ["admin@outsider.test", "ai@outsider.test"]
    r = api.patch(f"/auth/users/{owner_id}", headers=outsider, json={"is_active": False})
    assert r.status_code == 404
