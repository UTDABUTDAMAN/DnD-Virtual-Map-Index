from functools import wraps
from flask import session, redirect, url_for, request, g
from project import db
from project.main.models import User


def get_current_user():
    """Return the logged-in User object for the current request, or None."""
    if hasattr(g, '_current_user'):
        return g._current_user

    user_id = session.get('user_id')
    if not user_id:
        g._current_user = None
        return None

    user = db.session.get(User, user_id)
    if user is None:
        session.pop('user_id', None)
    g._current_user = user
    return user


def is_authenticated() -> bool:
    """Check if a user session is active and valid."""
    return get_current_user() is not None


def login_required(f):
    """Ensure the request has a valid authenticated user session."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_authenticated():
            return redirect(url_for('auth.login', next=request.path))
        return f(*args, **kwargs)
    return decorated_function
