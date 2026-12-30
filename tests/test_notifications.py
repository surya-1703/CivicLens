import secrets
from unittest.mock import patch

import pytest

from civiclens import create_app
from civiclens.extensions import db
from civiclens.models import (
    Category,
    Complaint,
    MaintenanceTeam,
    Notification,
    NotificationPreference,
    User,
)
from civiclens.notifications.service import notify_user, send_email_notification


PASSWORD = "a-strong-test-password-123"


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
        MAX_CONTENT_LENGTH = 6 * 1024 * 1024
        MAX_IMAGE_SIZE = 5 * 1024 * 1024
        MAIL_ENABLED = False

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        db.session.add(Category(name="Road Damage", is_active=True))
        db.session.commit()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def _create_user(email, role="citizen", name="Test User"):
    user = User(full_name=name, email=email, role=role)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.flush()
    return user


def _login(client, email, role):
    path = {
        "citizen": "/auth/citizen/login",
        "admin": "/auth/admin/login",
        "maintenance_team": "/auth/maintenance/login",
    }[role]
    return client.post(path, data={"email": email, "password": PASSWORD})


def test_in_app_notification_dedupe_and_unread_api(app):
    with app.app_context():
        citizen = _create_user("citizen@example.com", "citizen", "Citizen One")
        other = _create_user("other@example.com", "citizen", "Citizen Two")
        db.session.commit()

        first = notify_user(
            citizen,
            event_type="complaint_submitted",
            title="Report submitted",
            message="Your report was received.",
            dedupe_key="dedupe-1",
            commit=True,
        )
        duplicate = notify_user(
            citizen,
            event_type="complaint_submitted",
            title="Report submitted",
            message="Duplicate message.",
            dedupe_key="dedupe-1",
            commit=True,
        )
        assert first is not None
        assert duplicate is None
        first_id = first.id
        other_email = other.email

    client = app.test_client()
    _login(client, "citizen@example.com", "citizen")

    count_resp = client.get("/api/notifications/unread-count")
    assert count_resp.status_code == 200
    assert count_resp.get_json() == {"unread_count": 1}
    assert count_resp.headers["Cache-Control"] == "private, no-store"

    page = client.get("/notifications")
    assert page.status_code == 200
    assert b"Report submitted" in page.data

    # Other citizen cannot mark first citizen's notification as read
    other_client = app.test_client()
    _login(other_client, other_email, "citizen")
    assert other_client.post(f"/notifications/{first_id}/read").status_code == 404

    # Owner marks as read
    mark = client.post(f"/notifications/{first_id}/read", follow_redirects=True)
    assert mark.status_code == 200
    assert client.get("/api/notifications/unread-count").get_json() == {"unread_count": 0}


def test_mark_all_read_and_preferences(app):
    with app.app_context():
        citizen = _create_user("prefs@example.com")
        db.session.commit()
        notify_user(citizen, "complaint_submitted", "One", "First", commit=True)
        notify_user(citizen, "work_started", "Two", "Second", commit=True)

    client = app.test_client()
    _login(client, "prefs@example.com", "citizen")
    assert client.get("/api/notifications/unread-count").get_json() == {"unread_count": 2}

    client.post("/notifications/read-all", follow_redirects=True)
    assert client.get("/api/notifications/unread-count").get_json() == {"unread_count": 0}

    # Disable progress notifications
    resp = client.post(
        "/notifications/preferences",
        data={
            "in_app_enabled": "y",
            "email_enabled": "",
            "notify_status_changes": "y",
            "notify_assignments": "y",
            "notify_progress": "",
            "notify_resolution": "y",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        user = User.query.filter_by(email="prefs@example.com").first()
        prefs = NotificationPreference.query.filter_by(user_id=user.id).first()
        assert prefs.notify_progress is False
        assert prefs.email_enabled is False
        skipped = notify_user(user, "progress_updated", "Skip me", "Hidden", commit=True)
        assert skipped is None


def test_failed_email_delivery_is_handled_gracefully(app):
    app.config["MAIL_ENABLED"] = True
    app.config["MAIL_HOST"] = "smtp.example.invalid"
    app.config["MAIL_FROM"] = "noreply@example.com"

    with app.app_context():
        with patch("civiclens.notifications.service.smtplib.SMTP", side_effect=OSError("down")):
            sent = send_email_notification("user@example.com", "Test", "Body")
        assert sent is False


def test_complaint_workflow_notifications_omit_private_notes(app):
    with app.app_context():
        citizen = _create_user("rep@example.com", "citizen", "Reporter")
        admin_user = _create_user("adm@example.com", "admin", "Admin")
        team_user = _create_user("team@example.com", "maintenance_team", "Field Team")
        category = Category.query.first()
        team = MaintenanceTeam(name="Field Team", email=team_user.email, user=team_user, category_id=category.id)
        db.session.add(team)
        db.session.commit()
        cat_id = category.id
        team_id = team.id

    cit_client = app.test_client()
    _login(cit_client, "rep@example.com", "citizen")
    resp = cit_client.post(
        "/citizen/reports/new",
        data={
            "submission_key": "sub-notif-1",
            "title": "Large pothole on Oak St",
            "description": "Deep pothole creating a hazard near the intersection.",
            "category_id": str(cat_id),
            "address": "12 Oak Street",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        complaint = Complaint.query.first()
        cid = complaint.id
        cit_notes = Notification.query.filter_by(user_id=complaint.reporter_id).all()
        assert len(cit_notes) == 1
        admin_notes = Notification.query.join(User).filter(User.role == "admin").all()
        assert len(admin_notes) == 1

    admin_client = app.test_client()
    _login(admin_client, "adm@example.com", "admin")
    admin_client.post(
        f"/admin/complaints/{cid}/status",
        data={"status": "under_review", "reason": "INTERNAL_SECRET_TRIAGE_NOTE"},
    )
    admin_client.post(
        f"/admin/complaints/{cid}/status",
        data={"status": "verified", "reason": "INTERNAL_VERIFY_ONLY"},
    )
    admin_client.post(
        f"/admin/complaints/{cid}/assign",
        data={"team_id": str(team_id), "notes": "INTERNAL_ASSIGN_SECRET"},
    )

    with app.app_context():
        cit_texts = " ".join(
            n.message for n in Notification.query.filter_by(user_id=Complaint.query.first().reporter_id).all()
        )
        assert "INTERNAL_SECRET_TRIAGE_NOTE" not in cit_texts
        assert "INTERNAL_VERIFY_ONLY" not in cit_texts
        assert "INTERNAL_ASSIGN_SECRET" not in cit_texts
        team_user = User.query.filter_by(email="team@example.com").first()
        assert Notification.query.filter_by(user_id=team_user.id).count() == 1
