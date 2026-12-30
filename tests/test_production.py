import json
import logging
import secrets
from pathlib import Path

import pytest
from flask_migrate import upgrade

from civiclens import create_app
from civiclens.config import get_config
from civiclens.extensions import db
from civiclens.logging_config import JsonLogFormatter, redact_sensitive
from civiclens.reporting.uploads import (
    delete_uploaded_image,
    is_safe_upload_filename,
    resolve_upload_path,
)


def _strong_key():
    return secrets.token_hex(32)


@pytest.fixture
def prod_app(tmp_path):
    class ProdTestConfig:
        APP_ENV = "production"
        DEBUG = False
        TESTING = False
        SECRET_KEY = _strong_key()
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'prod_test.db').as_posix()}"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
        SESSION_COOKIE_HTTPONLY = True
        SESSION_COOKIE_SAMESITE = "Lax"
        SESSION_COOKIE_SECURE = True
        SESSION_COOKIE_NAME = "civiclens_session"
        REMEMBER_COOKIE_HTTPONLY = True
        REMEMBER_COOKIE_SAMESITE = "Lax"
        REMEMBER_COOKIE_SECURE = True
        PREFERRED_URL_SCHEME = "https"
        TRUST_PROXY_COUNT = 1
        LOG_LEVEL = "INFO"
        LOG_FORMAT = "json"
        WTF_CSRF_ENABLED = False
        UPLOAD_FOLDER = str(tmp_path / "uploads")
        MAX_CONTENT_LENGTH = 6 * 1024 * 1024
        MAX_IMAGE_SIZE = 5 * 1024 * 1024
        COMPLAINT_DELAY_DAYS = 14

    app = create_app(ProdTestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def test_security_headers_and_hsts_in_production(prod_app):
    client = prod_app.test_client()
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=(self)" in response.headers["Permissions-Policy"]
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "https://unpkg.com" in csp
    assert "https://*.tile.openstreetmap.org" in csp
    assert "max-age=31536000" in response.headers["Strict-Transport-Security"]
    assert response.headers.get("X-Request-ID")


def test_health_and_readiness_endpoints(prod_app, tmp_path):
    client = prod_app.test_client()

    live = client.get("/health")
    assert live.status_code == 200
    assert live.get_json() == {"status": "ok"}

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    payload = ready.get_json()
    assert payload["status"] == "ok"
    assert payload["checks"] == {"database": "ok", "storage": "ok"}
    assert ready.headers["Cache-Control"] == "no-store"

    prod_app.config["UPLOAD_FOLDER"] = str(tmp_path / "missing-dir")
    degraded = client.get("/health/ready")
    assert degraded.status_code == 503
    assert degraded.get_json()["checks"]["storage"] == "unavailable"


def test_graceful_error_handlers_html_and_json(prod_app):
    client = prod_app.test_client()

    html_404 = client.get("/does-not-exist")
    assert html_404.status_code == 404
    assert b"We could not find that page." in html_404.data

    api_404 = client.get("/api/does-not-exist")
    assert api_404.status_code == 404
    assert api_404.get_json() == {"error": "Not found."}


def test_upload_path_traversal_protection(tmp_path):
    folder = tmp_path / "uploads"
    folder.mkdir()
    valid_name = "0123456789abcdef0123456789abcdef.png"

    assert is_safe_upload_filename(valid_name) is True
    assert is_safe_upload_filename("admin-visible.png") is True
    assert is_safe_upload_filename("../secret.png") is False
    assert is_safe_upload_filename("..\\secret.png") is False
    assert is_safe_upload_filename("dir/secret.png") is False
    assert is_safe_upload_filename("bad..name.png") is False
    assert is_safe_upload_filename("0123456789abcdef0123456789abcdef.exe") is False

    resolved = resolve_upload_path(str(folder), valid_name)
    assert Path(resolved).parent == folder.resolve()

    with pytest.raises(ValueError):
        resolve_upload_path(str(folder), "../escape.png")

    target = folder / valid_name
    target.write_bytes(b"data")
    assert delete_uploaded_image(str(folder), valid_name) is True
    assert delete_uploaded_image(str(folder), "../escape.png") is False
    assert not target.exists()


def test_structured_json_logger_redacts_secrets_and_emails():
    data = {
        "password": "super-secret-password",
        "api_key": "sk-12345",
        "message": "Failed for alice@example.com",
    }
    redacted = redact_sensitive(data)
    assert redacted["password"] == "[REDACTED]"
    assert redacted["api_key"] == "[REDACTED]"
    assert "alice@example.com" not in redacted["message"]
    assert "[EMAIL]" in redacted["message"]

    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="civiclens",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="User bob@example.com signed in",
        args=(),
        exc_info=None,
    )
    record.event = "auth_login_success"
    record.context = {"password": "hidden", "role": "citizen"}
    parsed = json.loads(formatter.format(record))
    assert parsed["event"] == "auth_login_success"
    assert "[EMAIL]" in parsed["message"]
    assert parsed["context"]["password"] == "[REDACTED]"
    assert parsed["context"]["role"] == "citizen"


def test_alembic_upgrade_creates_all_tables(tmp_path):
    db_file = tmp_path / "alembic_test.db"
    env = {
        "APP_ENV": "development",
        "SECRET_KEY": _strong_key(),
        "DATABASE_URL": f"sqlite:///{db_file.as_posix()}",
    }
    cfg = get_config(env=env)
    app = create_app(cfg)
    with app.app_context():
        upgrade()
        tables = set(db.inspect(db.engine).get_table_names())
        assert {
            "users",
            "categories",
            "maintenance_teams",
            "complaints",
            "assignments",
            "task_updates",
            "task_update_photos",
            "status_history",
            "notifications",
            "notification_preferences",
        }.issubset(tables)
        db.session.remove()
        db.engine.dispose()


def test_wsgi_and_gunicorn_config_load(monkeypatch, tmp_path):
    import importlib
    import sys

    db_file = tmp_path / "wsgi_prod.db"
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", _strong_key())
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("UPLOAD_FOLDER", str(tmp_path / "wsgi_uploads"))
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)

    sys.modules.pop("wsgi", None)
    wsgi = importlib.import_module("wsgi")
    assert wsgi.app.config["APP_ENV"] == "production"
    assert wsgi.app.config["DEBUG"] is False

    gunicorn_conf = Path(__file__).resolve().parent.parent / "gunicorn.conf.py"
    namespace = {}
    exec(compile(gunicorn_conf.read_text(encoding="utf-8"), str(gunicorn_conf), "exec"), namespace)
    assert namespace["workers"] >= 2
    assert namespace["threads"] >= 1
    assert namespace["accesslog"] == "-"
    assert namespace["errorlog"] == "-"
