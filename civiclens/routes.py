import os

from flask import Blueprint, current_app, jsonify, render_template
from sqlalchemy import text

from .extensions import db


main = Blueprint("main", __name__)


@main.get("/")
def home():
    return render_template("home.html")


@main.get("/health")
def health_live():
    return jsonify(status="ok"), 200


@main.get("/health/ready")
def health_ready():
    checks = {"database": "ok", "storage": "ok"}
    status_code = 200

    try:
        db.session.execute(text("SELECT 1"))
    except Exception:
        current_app.logger.exception("Readiness check failed: database unavailable.")
        checks["database"] = "unavailable"
        status_code = 503

    upload_folder = current_app.config.get("UPLOAD_FOLDER")
    if not upload_folder or not os.path.isdir(upload_folder) or not os.access(upload_folder, os.W_OK):
        checks["storage"] = "unavailable"
        status_code = 503

    overall = "ok" if status_code == 200 else "degraded"
    response = jsonify(status=overall, checks=checks)
    response.headers["Cache-Control"] = "no-store"
    return response, status_code
