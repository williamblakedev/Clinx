"""FastAPI auth dependencies: current user resolution + RBAC enforcement."""

from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..constants import ROLE_ASSISTANT
from ..db import get_db
from ..models import User
from .security import decode_token

_bearer = HTTPBearer(auto_error=False)


@dataclass
class AuthContext:
    """Resolved identity for the current request."""

    user_id: str
    organization_id: str
    role: str
    email: str
    session_id: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_write(self) -> bool:
        return self.role in ("admin", "reviewer")


def _context_from_token(token: str, db: Session) -> AuthContext:
    try:
        payload = decode_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired"
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        ) from exc

    user_id = payload.get("sub")
    user = db.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive"
        )

    return AuthContext(
        user_id=user.id,
        organization_id=user.organization_id,
        role=user.role,
        email=user.email,
        session_id=payload.get("sid", ""),
    )


def get_any_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> AuthContext:
    """Whoever is signed in, an AI assistant included. Use it only where an assistant may go."""
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _context_from_token(creds.credentials, db)


def get_current_user(ctx: AuthContext = Depends(get_any_user)) -> AuthContext:
    """The signed-in person. An AI assistant's login is refused, so a new route is closed to it by default."""
    if ctx.role == ROLE_ASSISTANT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not available to an AI assistant")
    return ctx


def get_assistant(ctx: AuthContext = Depends(get_any_user)) -> AuthContext:
    if ctx.role != ROLE_ASSISTANT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Requires role: {ROLE_ASSISTANT}")
    return ctx


def get_optional_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> AuthContext | None:
    if creds is None or not creds.credentials:
        return None
    try:
        return _context_from_token(creds.credentials, db)
    except HTTPException:
        return None


def require_role(*roles: str):
    """Dependency factory enforcing that the caller holds one of ``roles``."""

    def _dep(ctx: AuthContext = Depends(get_current_user)) -> AuthContext:
        if roles and ctx.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(roles)}",
            )
        return ctx

    return _dep
