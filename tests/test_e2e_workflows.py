import secrets

import pytest

from civiclens import create_app
from civiclens.extensions import db
from civiclens.models import Category, Complaint, MaintenanceTeam, Notification, TaskUpdate, User


PASSWORD = "a-strong-e2e-password-123"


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
        COMPLAINT_DELAY_DAYS = 14

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        db.session.add(Category(name="Water Leakage", is_active=True))
        admin = User(full_name="Chief Admin", email="admin@example.com", role="admin")
        admin.set_password(PASSWORD)
        db.session.add(admin)
        db.session.commit()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_complete_citizen_admin_maintenance_workflow(app):
    citizen_client = app.test_client()
    admin_client = app.test_client()
    maint_client = app.test_client()

    # 1. Citizen registers
    reg = citizen_client.post(
        "/auth/citizen/register",
        data={
            "full_name": "Alex Citizen",
            "email": "alex@example.com",
            "phone": "+1 555 222 3333",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
        },
        follow_redirects=True,
    )
    assert reg.status_code == 200

    with app.app_context():
        cat_id = Category.query.filter_by(name="Water Leakage").first().id

    # 2. Citizen submits complaint & edits it
    submit = citizen_client.post(
        "/citizen/reports/new",
        data={
            "submission_key": "e2e-submit-1",
            "title": "Burst pipe near park",
            "description": "Water is steadily leaking onto the footpath.",
            "category_id": str(cat_id),
            "address": "42 Park Avenue",
            "latitude": "12.9716",
            "longitude": "77.5946",
        },
        follow_redirects=True,
    )
    assert submit.status_code == 200
    assert b"Burst pipe near park" in submit.data

    with app.app_context():
        complaint = Complaint.query.first()
        cid = complaint.id

    edit = citizen_client.post(
        f"/citizen/reports/{cid}/edit",
        data={
            "title": "Burst main pipe near park",
            "description": "Water is steadily leaking onto the footpath and road.",
            "category_id": str(cat_id),
            "address": "42 Park Avenue",
            "latitude": "12.9716",
            "longitude": "77.5946",
        },
        follow_redirects=True,
    )
    assert edit.status_code == 200

    # 3. Admin logs in, creates maintenance team, reviews, verifies, sets priority, assigns
    assert admin_client.post(
        "/auth/admin/login", data={"email": "admin@example.com", "password": PASSWORD}
    ).status_code == 302

    admin_client.post(
        "/admin/maintenance-accounts/new",
        data={
            "full_name": "Water Works Team",
            "email": "water@example.com",
            "phone": "+1 555 444 5555",
            "category_id": str(cat_id),
            "password": PASSWORD,
            "confirm_password": PASSWORD,
        },
        follow_redirects=True,
    )
    with app.app_context():
        team = MaintenanceTeam.query.filter_by(email="water@example.com").first()
        team_id = team.id

    admin_client.post(f"/admin/complaints/{cid}/priority", data={"priority": "high"})
    admin_client.post(f"/admin/complaints/{cid}/status", data={"status": "under_review", "reason": "Reviewing"})
    admin_client.post(f"/admin/complaints/{cid}/status", data={"status": "verified", "reason": "Confirmed", "share_with_citizen": "y"})
    admin_client.post(f"/admin/complaints/{cid}/assign", data={"team_id": str(team_id), "notes": "Dispatch today"})

    # 4. Maintenance logs in, accepts, starts, adds public progress, submits completion
    assert maint_client.post(
        "/auth/maintenance/login", data={"email": "water@example.com", "password": PASSWORD}
    ).status_code == 302

    maint_client.post(f"/maintenance/tasks/{cid}/accept")
    maint_client.post(f"/maintenance/tasks/{cid}/start")
    maint_client.post(
        f"/maintenance/tasks/{cid}/progress",
        data={"notes": "Isolated valve and started replacement.", "share_with_citizen": "y"},
    )
    maint_client.post(
        f"/maintenance/tasks/{cid}/completion-request",
        data={"notes": "Pipe replaced and leak stopped."},
    )

    with app.app_context():
        first_req = TaskUpdate.query.filter_by(update_type="completion_request").first()
        first_req_id = first_req.id

    # 5. Admin returns completion once; maintenance sees feedback and resubmits
    admin_client.post(
        f"/admin/completion-requests/{first_req_id}/review",
        data={"decision": "return", "reason": "Please confirm pressure test."},
    )
    task_page = maint_client.get(f"/maintenance/tasks/{cid}")
    assert b"Please confirm pressure test." in task_page.data

    maint_client.post(
        f"/maintenance/tasks/{cid}/completion-request",
        data={"notes": "Pressure test passed with zero leaks."},
    )

    with app.app_context():
        second_req = (
            TaskUpdate.query.filter_by(update_type="completion_request", review_status="pending")
            .first()
        )
        second_req_id = second_req.id

    # 6. Admin approves resolution
    admin_client.post(
        f"/admin/completion-requests/{second_req_id}/review",
        data={"decision": "approve", "reason": "Verified on site.", "share_with_citizen": "y"},
    )

    # 7. Verify final state across all three portals & notifications
    with app.app_context():
        final = db.session.get(Complaint, cid)
        assert final.status == "resolved"
        citizen_user = User.query.filter_by(email="alex@example.com").first()
        titles = [n.title for n in Notification.query.filter_by(user_id=citizen_user.id).all()]
        assert any("submitted" in t.lower() for t in titles)
        assert any("resolved" in t.lower() for t in titles)

    citizen_detail = citizen_client.get(f"/citizen/reports/{cid}")
    assert citizen_detail.status_code == 200
    assert b"Pressure test passed with zero leaks." in citizen_detail.data

    history_page = maint_client.get("/maintenance/history")
    assert history_page.status_code == 200
    assert b"Burst main pipe near park" in history_page.data
