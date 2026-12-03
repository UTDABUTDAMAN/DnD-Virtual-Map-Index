from typing import Optional
from urllib.parse import urlparse, urljoin
from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session

from project.database import get_db, set_rls_auth_mode, set_rls_user
from project.main.models import User
from project.templating import templates, flash
from project.auth.security import create_access_token, set_auth_cookie, clear_auth_cookie
from project.auth.dependencies import get_optional_user, get_current_user

router = APIRouter()


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserInfoResponse(BaseModel):
    id: int
    username: str
    email: str


def is_safe_url(request: Request, target: Optional[str]) -> bool:
    """Ensure redirect URL points to the same host and is a safe relative/local path."""
    if not target:
        return False
    base = str(request.base_url)
    ref_url = urlparse(base)
    test_url = urlparse(urljoin(base, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


def _lookup_user_by_identifier(db: Session, identifier: str) -> Optional[User]:
    clean = identifier.strip()
    if not clean:
        return None
    set_rls_auth_mode(db, "lookup")
    try:
        return db.execute(
            select(User).where(
                or_(
                    func.lower(User.username) == clean.lower(),
                    func.lower(User.email) == clean.lower(),
                )
            )
        ).scalar_one_or_none()
    finally:
        set_rls_auth_mode(db, None)


@router.get("/register", name="register")
def register_page(
    request: Request,
    next: Optional[str] = None,
    current_user: Optional[User] = Depends(get_optional_user),
):
    if current_user is not None:
        return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "auth/register.html", {"next": next})


@router.post("/register", name="register_post")
def register_submit(
    request: Request,
    username: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    confirm_password: str = Form(""),
    next: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    clean_username = username.strip()
    clean_email = email.strip().lower()

    def render_error(msg: str):
        flash(request, msg, "error")
        return templates.TemplateResponse(
            request,
            "auth/register.html",
            {"username": clean_username, "email": clean_email, "next": next},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if not clean_username or len(clean_username) < 3 or len(clean_username) > 80:
        return render_error("Username must be between 3 and 80 characters.")

    if not clean_email or "@" not in clean_email or len(clean_email) > 255:
        return render_error("Please provide a valid email address.")

    if not password or len(password) < 6:
        return render_error("Password must be at least 6 characters long.")

    if password != confirm_password:
        return render_error("Passwords do not match.")

    set_rls_auth_mode(db, "lookup")
    try:
        existing = db.execute(
            select(User).where(
                or_(
                    func.lower(User.username) == clean_username.lower(),
                    func.lower(User.email) == clean_email.lower(),
                )
            )
        ).scalar_one_or_none()
    finally:
        set_rls_auth_mode(db, None)

    if existing:
        if existing.username.lower() == clean_username.lower():
            return render_error("That username is already taken.")
        return render_error("An account with that email already exists.")

    user = User(username=clean_username, email=clean_email)
    user.set_password(password)
    set_rls_auth_mode(db, "register")
    db.add(user)
    db.flush()
    set_rls_user(db, user.id)
    set_rls_auth_mode(db, None)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.username)
    flash(request, f"Account created! Welcome, {user.username}.", "success")

    target = next if is_safe_url(request, next) else str(request.url_for("dashboard"))
    response = RedirectResponse(url=target, status_code=status.HTTP_303_SEE_OTHER)
    set_auth_cookie(response, token)
    return response


@router.get("/login", name="login")
def login_page(
    request: Request,
    next: Optional[str] = None,
    current_user: Optional[User] = Depends(get_optional_user),
):
    if current_user is not None:
        return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "auth/login.html", {"next": next})


@router.post("/login", name="login_post")
def login_submit(
    request: Request,
    identifier: str = Form(""),
    password: str = Form(""),
    next: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    clean_identifier = identifier.strip()
    if not clean_identifier or not password:
        flash(request, "Please enter your username/email and password.", "error")
        return templates.TemplateResponse(
            request,
            "auth/login.html",
            {"identifier": clean_identifier, "next": next},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user = _lookup_user_by_identifier(db, clean_identifier)
    if user and user.check_password(password):
        token = create_access_token(user.id, user.username)
        flash(request, f"Welcome back, {user.username}!", "success")
        target = next if is_safe_url(request, next) else str(request.url_for("dashboard"))
        response = RedirectResponse(url=target, status_code=status.HTTP_303_SEE_OTHER)
        set_auth_cookie(response, token)
        return response

    flash(request, "Invalid username/email or password.", "error")
    return templates.TemplateResponse(
        request,
        "auth/login.html",
        {"identifier": clean_identifier, "next": next},
        status_code=status.HTTP_401_UNAUTHORIZED,
    )


@router.get("/logout", name="logout")
def logout(request: Request):
    flash(request, "You have been logged out.", "info")
    response = RedirectResponse(url=request.url_for("login"), status_code=status.HTTP_303_SEE_OTHER)
    clear_auth_cookie(response)
    return response


@router.post("/auth/token", response_model=TokenResponse, name="oauth2_token")
def oauth2_token(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    """OAuth2 Password Flow token endpoint accepting username or email."""
    user = _lookup_user_by_identifier(db, form_data.username)
    if not user or not user.check_password(form_data.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = create_access_token(user.id, user.username)
    return TokenResponse(access_token=token, token_type="bearer")


@router.get("/auth/me", response_model=UserInfoResponse, name="auth_me")
def read_users_me(current_user: User = Depends(get_current_user)):
    """Return the authenticated user's profile (works via OAuth2 Bearer or JWT cookie)."""
    return UserInfoResponse(
        id=current_user.id,
        username=current_user.username,
        email=current_user.email,
    )
