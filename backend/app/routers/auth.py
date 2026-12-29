from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..auth.deps import AuthContext, get_current_user, require_role
from ..auth.security import create_access_token, hash_password, verify_password
from ..constants import ROLES
from ..db import get_db
from ..models import User
from ..schemas import (
    CreateUserRequest,
    LoginRequest,
    TokenResponse,
    UpdateUserRequest,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id,
        organization_id=u.organization_id,
        email=u.email,
        full_name=u.full_name,
        role=u.role,
        is_active=u.is_active,
    )


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.scalars(select(User).where(User.email == body.email)).first()
    if user is None or not verify_password(body.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="User is inactive"
        )

    session_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=user.id,
        organization_id=user.organization_id,
        role=user.role,
        session_id=session_id,
    )
    audit.record(
        db,
        event_type="auth.login",
        action_type="login",
        organization_id=user.organization_id,
        actor=user.email,
        user_id=user.id,
        session_id=session_id,
        payload={"email": user.email},
    )
    db.commit()
    return TokenResponse(access_token=token, user=_user_out(user))


@router.get("/me", response_model=UserOut)
def me(ctx: AuthContext = Depends(get_current_user), db: Session = Depends(get_db)) -> UserOut:
    user = db.get(User, ctx.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return _user_out(user)


@router.get("/users", response_model=list[UserOut])
def list_users(
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> list[UserOut]:
    users = db.scalars(
        select(User)
        .where(User.organization_id == ctx.organization_id)
        .order_by(User.created_at.asc())
    ).all()
    return [_user_out(u) for u in users]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    body: CreateUserRequest,
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> UserOut:
    if body.role not in ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of {ROLES}")

    existing = db.scalars(
        select(User).where(
            User.organization_id == ctx.organization_id, User.email == body.email
        )
    ).first()
    if existing is not None:
        raise HTTPException(status_code=409, detail="Email already exists in organization")

    user = User(
        organization_id=ctx.organization_id,
        email=body.email,
        hashed_password=hash_password(body.password),
        full_name=body.full_name,
        role=body.role,
        is_active=True,
    )
    db.add(user)
    audit.record(
        db,
        event_type="user.created",
        action_type="create",
        organization_id=ctx.organization_id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        after={"email": body.email, "role": body.role},
    )
    db.commit()
    db.refresh(user)
    return _user_out(user)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    body: UpdateUserRequest,
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> UserOut:
    user = db.get(User, user_id)
    if user is None or user.organization_id != ctx.organization_id:
        raise HTTPException(status_code=404, detail="User not found")
    if body.role is not None and body.role not in ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of {ROLES}")

    before = {"role": user.role, "is_active": user.is_active, "full_name": user.full_name}
    if body.role is not None:
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.full_name is not None:
        user.full_name = body.full_name

    audit.record(
        db,
        event_type="user.updated",
        action_type="update",
        organization_id=ctx.organization_id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        before=before,
        after={"role": user.role, "is_active": user.is_active, "full_name": user.full_name},
    )
    db.commit()
    db.refresh(user)
    return _user_out(user)
