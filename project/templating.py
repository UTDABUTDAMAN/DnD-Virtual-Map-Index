import os
from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from project.config import BASE_DIR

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


templates.env.globals["get_flashed_messages"] = get_flashed_messages
