import os
from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from markupsafe import Markup, escape
from project.config import BASE_DIR, settings

TEMPLATE_DIRS = [
    os.path.join(BASE_DIR, "main", "templates"),
    os.path.join(BASE_DIR, "auth", "templates"),
]

templates = Jinja2Templates(directory=TEMPLATE_DIRS)


def flash(request: Request, message: str, category: str = "info") -> None:
    """Store a flash message in the signed session cookie."""
    flashes = request.session.get("_flashes", [])
    flashes.append([category, message])
    request.session["_flashes"] = flashes


@pass_context
def get_flashed_messages(context, with_categories: bool = False):
    """Pop and return flash messages for Jinja templates."""
    request = context.get("request")
    if request is None or "_flashes" not in request.session:
        return []
    messages = request.session.pop("_flashes", [])
    if with_categories:
        return [(cat, msg) for cat, msg in messages]
    return [msg for _, msg in messages]


def csrf_token(request: Request) -> str:
    """Return the active CSRF token for the current request."""
    return getattr(request.state, "csrf_token", None) or request.cookies.get(settings.CSRF_COOKIE_NAME, "")


def csrf_input(request: Request) -> Markup:
    """Render a hidden CSRF form input."""
    token = escape(csrf_token(request))
    return Markup(f'<input type="hidden" name="csrf_token" value="{token}">')


def csp_nonce(request: Request) -> str:
    """Return the per-request CSP nonce."""
    return getattr(request.state, "csp_nonce", "")


templates.env.globals["get_flashed_messages"] = get_flashed_messages
templates.env.globals["csrf_token"] = csrf_token
templates.env.globals["csrf_input"] = csrf_input
templates.env.globals["csp_nonce"] = csp_nonce
