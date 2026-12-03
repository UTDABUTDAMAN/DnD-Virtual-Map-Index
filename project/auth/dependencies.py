from typing import Optional
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from project.config import settings
from project.database import get_db, set_rls_user
from project.main.models import User
from project.auth.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


class RequiresLoginException(Exception):
    """Raised when an unauthenticated browser request hits a protected HTML route."""

    def __init__(self, next_url: str = "/dashboard"):
        self.next_url = next_url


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
    if not token:
        return None

    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        return None

    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        return None

    set_rls_user(db, user_id)
    return db.get(User, user_id)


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
