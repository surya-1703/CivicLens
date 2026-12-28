from flask import Blueprint


maintenance = Blueprint("maintenance", __name__, url_prefix="/maintenance")

from . import routes
