import secrets
from typing import Optional
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from project.config import settings
from project.database import get_db, set_rls_user
from project.main.models import RevokedToken, User
from project.auth.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


class RequiresLoginException(Exception):
    """Raised when an unauthenticated browser request hits a protected HTML route."""

    def __init__(self, next_url: str = "/dashboard"):
        self.next_url = next_url


def resolve_user_from_token(db: Session, token: Optional[str]) -> Optional[User]:
    """Validate a JWT string and return the matching User if token_version is current."""
    if not token:
        return None

    payload = decode_access_token(token)
    if not payload or "sub" not in payload or "tv" not in payload or "jti" not in payload:
        return None

    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti:
        return None

    try:
        user_id = int(payload["sub"])
        token_version = int(payload["tv"])
    except (TypeError, ValueError):
        return None

    set_rls_user(db, user_id)
    user = db.get(User, user_id)
    if user is None or user.token_version != token_version:
        return None
    if db.get(RevokedToken, jti) is not None:
        return None
    return user


def get_optional_user(
    request: Request,
    db: Session = Depends(get_db),
    bearer_token: Optional[str] = Depends(oauth2_scheme),
) -> Optional[User]:
    """
    Resolve the authenticated User from either an OAuth2 Bearer token
    or the HttpOnly JWT cookie. Returns None if missing or invalid.
    """
    token = bearer_token or request.cookies.get(settings.ACCESS_TOKEN_COOKIE_NAME)
    return resolve_user_from_token(db, token)


def get_current_user(
    request: Request,
    user: Optional[User] = Depends(get_optional_user),
) -> User:
    """Require a valid JWT (Bearer header or HttpOnly cookie)."""
    if user is not None:
        return user

    auth_header = request.headers.get("authorization", "")
    accept_header = request.headers.get("accept", "")
    is_api_request = (
        auth_header.lower().startswith("bearer ")
        or request.url.path.startswith("/auth/me")
        or ("application/json" in accept_header and "text/html" not in accept_header)
    )

    if is_api_request:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    raise RequiresLoginException(next_url=request.url.path)


async def verify_csrf(connection: HTTPConnection) -> None:
    """Enforce CSRF token validation on cookie-authenticated state-changing HTTP requests."""
    if not isinstance(connection, Request):
        return

    request = connection
    if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
        return

    # OAuth2 Password Flow endpoint authenticates via credentials, not cookies
    if request.url.path == "/auth/token":
        return

    # API clients using Authorization: Bearer are not vulnerable to ambient cookie CSRF
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return

    # Unauthenticated requests carry no ambient auth cookie, except login/register
    # which require pre-auth CSRF protection
    if (
        settings.ACCESS_TOKEN_COOKIE_NAME not in request.cookies
        and request.url.path not in ("/login", "/register")
    ):
        return

    cookie_token = request.cookies.get(settings.CSRF_COOKIE_NAME)
    if not cookie_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token missing",
        )

    submitted_token = request.headers.get("x-csrf-token")
    if not submitted_token:
        content_type = request.headers.get("content-type", "").lower()
        if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
            form = await request.form()
            raw_token = form.get("csrf_token")
            submitted_token = raw_token if isinstance(raw_token, str) else None

    if not submitted_token or not secrets.compare_digest(cookie_token, submitted_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token missing or invalid",
        )
