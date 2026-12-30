import json
import secrets
from pathlib import Path

import pytest

from civiclens import create_app
from civiclens.extensions import db


@pytest.fixture
def app(tmp_path):
    class TestConfig:
        TESTING = True
        APP_ENV = "testing"
        SECRET_KEY = secrets.token_hex(32)
        SQLALCHEMY_DATABASE_URI = "sqlite://"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        WTF_CSRF_ENABLED = False
        UPLOAD_FOLDER = str(tmp_path / "uploads")

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def test_pwa_manifest_icons_and_offline_fallback(app):
    client = app.test_client()

    manifest_resp = client.get("/static/manifest.webmanifest")
    assert manifest_resp.status_code == 200
    manifest = json.loads(manifest_resp.data)
    assert manifest["name"] == "CivicLens"
    assert manifest["display"] == "standalone"
    assert len(manifest["icons"]) >= 2

    assert client.get("/static/icons/icon-192.svg").status_code == 200
    assert client.get("/static/icons/icon-512.svg").status_code == 200
    offline = client.get("/static/offline.html")
    assert offline.status_code == 200
    assert b"does not store private complaint details offline" in offline.data


def test_service_worker_excludes_private_routes():
    sw_path = Path(__file__).resolve().parent.parent / "civiclens" / "static" / "sw.js"
    content = sw_path.read_text(encoding="utf-8")
    for prefix in ("/api/", "/citizen/", "/admin/", "/maintenance/", "/notifications", "/auth/", "/map"):
        assert prefix in content


def test_homepage_links_manifest_and_accessibility_skip_link(app):
    resp = app.test_client().get("/")
    assert resp.status_code == 200
    assert b"manifest.webmanifest" in resp.data
    assert b"js/pwa.js" in resp.data
    assert b"Skip to content" in resp.data
