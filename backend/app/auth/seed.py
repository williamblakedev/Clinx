"""Seed the default organization + admin user from env on startup.

The default organization row is created by the v2 migration; here we ensure an
admin user exists so the system is usable immediately after deployment.
"""

from __future__ import annotations

from sqlalchemy import select

from ..config import get_settings
from ..constants import DEFAULT_ORG_ID, ROLE_ADMIN
from ..db import SessionLocal
from ..models import Organization, User
from .security import hash_password

settings = get_settings()


def seed_admin() -> None:
    if not settings.admin_email or not settings.admin_password:
        return

    db = SessionLocal()
    try:
        org = db.get(Organization, DEFAULT_ORG_ID)
        if org is None:
            org = Organization(
                id=DEFAULT_ORG_ID,
                name=settings.default_org_name,
                slug=settings.default_org_slug,
                default_mode=settings.deployment_mode,
            )
            db.add(org)
            db.flush()

        existing = db.scalars(
            select(User).where(
                User.organization_id == DEFAULT_ORG_ID,
                User.email == settings.admin_email,
            )
        ).first()
        if existing is None:
            db.add(
                User(
                    organization_id=DEFAULT_ORG_ID,
                    email=settings.admin_email,
                    hashed_password=hash_password(settings.admin_password),
                    full_name="Administrator",
                    role=ROLE_ADMIN,
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()
