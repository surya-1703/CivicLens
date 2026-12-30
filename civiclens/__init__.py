import os
import uuid

import click
from flask import Flask, g, jsonify, render_template, request
from flask_login import current_user
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config, get_config, validate_config
from .extensions import csrf, db, login_manager, migrate
from .logging_config import configure_logging


_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://unpkg.com; "
    "img-src 'self' data: https://*.tile.openstreetmap.org https://unpkg.com; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _wants_json_response():
    return request.path.startswith("/api/") or (
        request.accept_mimetypes.best == "application/json"
        and not request.accept_mimetypes.accept_html
    )


def create_app(config_class=None):
    app = Flask(__name__, instance_relative_config=True)
    if config_class is None or config_class is Config:
        resolved_config = get_config()
    elif isinstance(config_class, str):
        resolved_config = get_config(config_class)
    else:
        resolved_config = config_class

    app.config.from_object(resolved_config)
    validate_config(app.config)
    configure_logging(app)

    proxy_count = int(app.config.get("TRUST_PROXY_COUNT") or 0)
    if proxy_count > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=proxy_count,
            x_proto=proxy_count,
            x_host=proxy_count,
            x_prefix=proxy_count,
        )

    os.makedirs(app.instance_path, exist_ok=True)
    if not app.config.get("UPLOAD_FOLDER"):
        app.config["UPLOAD_FOLDER"] = os.path.join(app.instance_path, "uploads")
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    csrf.init_app(app)
    login_manager.init_app(app)

    from . import models  # noqa: F401
    from .admin import admin
    from .auth import auth
    from .commands import register_cli_commands
    from .maintenance import maintenance
    from .maps import maps
    from .notifications import notifications
    from .notifications.service import unread_notification_count
    from .portals import portals
    from .reporting.routes import reporting
    from .routes import main

    app.register_blueprint(main)
    app.register_blueprint(admin)
    app.register_blueprint(auth)
    app.register_blueprint(portals)
    app.register_blueprint(maintenance)
    app.register_blueprint(maps)
    app.register_blueprint(notifications)
    app.register_blueprint(reporting)
    register_cli_commands(app)

    @app.before_request
    def _assign_request_id():
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]

    @app.after_request
    def _apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(self), camera=(), microphone=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy", _CONTENT_SECURITY_POLICY
        )
        if request.is_secure or app.config.get("APP_ENV") == "production":
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        if getattr(g, "request_id", None):
            response.headers.setdefault("X-Request-ID", g.request_id)
        return response

    @app.context_processor
    def _inject_notification_count():
        if current_user.is_authenticated:
            try:
                count = unread_notification_count(current_user.id)
            except Exception:
                count = 0
            return {"unread_notifications": count}
        return {"unread_notifications": 0}

    @app.cli.command("init-db")
    def init_db():
        """Create the application's database tables."""
        db.create_all()
        click.echo("Database tables created.")

    @app.errorhandler(400)
    def bad_request(error):
        if _wants_json_response():
            return jsonify(error=error.description or "Bad request."), 400
        return render_template("400.html", error_message=error.description), 400

    @app.errorhandler(403)
    def forbidden(_error):
        if _wants_json_response():
            return jsonify(error="Forbidden."), 403
        return render_template("403.html"), 403

    @app.errorhandler(404)
    def not_found(_error):
        if _wants_json_response():
            return jsonify(error="Not found."), 404
        return render_template("404.html"), 404

    @app.errorhandler(413)
    def request_too_large(_error):
        if _wants_json_response():
            return jsonify(error="Request payload too large."), 413
        return render_template("413.html"), 413

    @app.errorhandler(500)
    def internal_server_error(error):
        db.session.rollback()
        app.logger.error(
            "Unhandled server error",
            exc_info=error,
            extra={"event": "internal_server_error"},
        )
        if _wants_json_response():
            return jsonify(error="An unexpected server error occurred."), 500
        return render_template("500.html"), 500

    return app

