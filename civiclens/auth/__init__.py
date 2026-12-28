from functools import wraps

from flask import abort
from flask_login import current_user, login_required

from ..extensions import db, login_manager
from ..models import User
from .routes import auth


@login_manager.user_loader
def load_user(user_id):
    if not user_id or not user_id.isdecimal():
        return None
    user = db.session.get(User, int(user_id))
    return user if user and user.is_active else None


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator
