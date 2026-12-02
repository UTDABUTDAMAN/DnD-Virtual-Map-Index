import os
from urllib.parse import quote
from fastapi import FastAPI, Request, status
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from project.config import settings, BASE_DIR
from project.auth.dependencies import RequiresLoginException
from project.auth.routes import router as auth_router
from project.main.routes import router as main_router


def create_app(
    upload_folder: str | None = None,
    documents_folder: str | None = None,
    max_upload_bytes: int | None = None,
) -> FastAPI:
    app = FastAPI(
        title="DnD Virtual Map Index",
        description="Multi-campaign interactive PDF map manager with JWT Cookie & OAuth2 authentication.",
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
    )

    static_dir = os.path.join(BASE_DIR, "static")
    if os.path.isdir(static_dir):
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.exception_handler(RequiresLoginException)
    async def requires_login_handler(request: Request, exc: RequiresLoginException):
        next_param = quote(exc.next_url, safe="")
        login_url = f"{request.url_for('login')}?next={next_param}"
        return RedirectResponse(url=login_url, status_code=status.HTTP_303_SEE_OTHER)

    app.include_router(auth_router)
    app.include_router(main_router)

    return app
