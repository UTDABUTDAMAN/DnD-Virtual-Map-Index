import os
import secrets
from urllib.parse import quote
from fastapi import Depends, FastAPI, Request, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from project.config import settings, BASE_DIR
from project.auth.dependencies import RequiresLoginException, verify_csrf
from project.auth.routes import router as auth_router
from project.auth.security import decode_access_token
from project.jobs import app_lifespan
from project.main.routes import router as main_router
from project.templating import flash


def _build_csp_policy(nonce: str) -> str:
    return (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}' https://cdnjs.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
        "worker-src 'self' blob: https://cdnjs.cloudflare.com; "
        "img-src 'self' data: blob:; "
        "connect-src 'self' ws: wss:; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )


def create_app(
    upload_folder: str | None = None,
    documents_folder: str | None = None,
    max_upload_bytes: int | None = None,
) -> FastAPI:
    settings.validate_security_settings()

    app = FastAPI(
        title="Nat20MapNotes",
        description="Multi-campaign interactive PDF map manager with JWT Cookie & OAuth2 authentication.",
        dependencies=[Depends(verify_csrf)],
        lifespan=app_lifespan,
    )

    app.state.upload_folder = upload_folder or settings.UPLOAD_FOLDER
    app.state.documents_folder = documents_folder or settings.DOCUMENTS_FOLDER
    app.state.max_upload_bytes = max_upload_bytes or settings.MAX_UPLOAD_BYTES

    os.makedirs(app.state.upload_folder, exist_ok=True)

    # Session middleware for lightweight flash messages across redirects
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.SECRET_KEY,
        session_cookie="dnd_flash_session",
        same_site="lax",
        https_only=settings.COOKIE_SECURE,
    )

    static_dir = os.path.join(BASE_DIR, "static")
    if os.path.isdir(static_dir):
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.exception_handler(RequiresLoginException)
    async def requires_login_handler(request: Request, exc: RequiresLoginException):
        next_param = quote(exc.next_url, safe="")
        login_url = f"{request.url_for('login')}?next={next_param}"
        return RedirectResponse(url=login_url, status_code=status.HTTP_303_SEE_OTHER)

    @app.exception_handler(StarletteHTTPException)
    async def browser_fallback_http_handler(request: Request, exc: StarletteHTTPException):
        accept = request.headers.get("accept", "")
        auth_header = request.headers.get("authorization", "")
        is_browser_get = (
            request.method == "GET"
            and "text/html" in accept
            and not auth_header.lower().startswith("bearer ")
            and not request.url.path.startswith("/static/")
        )
        if is_browser_get and exc.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND):
            cookie_token = request.cookies.get(settings.ACCESS_TOKEN_COOKIE_NAME)
            if cookie_token and decode_access_token(cookie_token) is not None:
                detail = exc.detail if isinstance(exc.detail, str) and exc.detail != "Not Found" else "Page not found."
                flash(request, detail, "error")
                return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)
            return RedirectResponse(url=request.url_for("login"), status_code=status.HTTP_303_SEE_OTHER)
        return await http_exception_handler(request, exc)

    @app.middleware("http")
    async def security_and_csrf_middleware(request: Request, call_next):
        existing_csrf = request.cookies.get(settings.CSRF_COOKIE_NAME)
        if existing_csrf:
            request.state.csrf_token = existing_csrf
        else:
            request.state.csrf_token = secrets.token_urlsafe(32)
        request.state.csp_nonce = secrets.token_urlsafe(16)

        response = await call_next(request)

        if not existing_csrf:
            response.set_cookie(
                key=settings.CSRF_COOKIE_NAME,
                value=request.state.csrf_token,
                httponly=True,
                samesite="lax",
                secure=settings.COOKIE_SECURE,
                path="/",
            )

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Content-Security-Policy", _build_csp_policy(request.state.csp_nonce))
        if settings.COOKIE_SECURE:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    app.include_router(auth_router)
    app.include_router(main_router)

    return app
