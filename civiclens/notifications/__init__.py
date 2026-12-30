from flask import Blueprint

notifications = Blueprint("notifications", __name__)

from . import routes  # noqa: E402, F401
