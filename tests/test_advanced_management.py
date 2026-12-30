import secrets

import pytest

from civiclens import create_app
from civiclens.extensions import db
from civiclens.models import (
    Category,
    Complaint,
    MaintenanceTeam,
    StatusHistory,
    User,
)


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
        COMPLAINT_DELAY_DAYS = 14

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        db.session.add_all(
            [
                Category(name="Road Damage", is_active=True),
                Category(name="Streetlights", is_active=True),
            ]
        )
        db.session.commit()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def _user(email, role="citizen", name="User"):
    u = User(full_name=name, email=email, role=role)
    u.set_password(PASSWORD)
    db.session.add(u)
    db.session.flush()
    return u


def _login(client, email, role):
    path = {
        "citizen": "/auth/citizen/login",
        "admin": "/auth/admin/login",
        "maintenance_team": "/auth/maintenance/login",
    }[role]
    return client.post(path, data={"email": email, "password": PASSWORD})


def test_citizen_edit_cancel_and_filter_reports(app):
    with app.app_context():
        _user("c@example.com", "citizen", "Citizen")
        cats = Category.query.order_by(Category.id).all()
        c1_id, c2_id = cats[0].id, cats[1].id
        db.session.commit()

    client = app.test_client()
    _login(client, "c@example.com", "citizen")

    client.post(
        "/citizen/reports/new",
        data={
            "submission_key": "k-edit-1",
            "title": "Initial pothole title",
            "description": "Long enough initial complaint description here.",
            "category_id": str(c1_id),
            "address": "10 Main Road",
        },
    )
    client.post(
        "/citizen/reports/new",
        data={
            "submission_key": "k-edit-2",
            "title": "Flickering lamp",
            "description": "Streetlight flickers throughout the night.",
            "category_id": str(c2_id),
            "address": "22 Elm Avenue",
        },
    )

    with app.app_context():
        r1 = Complaint.query.filter_by(submission_key="k-edit-1").first()
        r1_id = r1.id

    # Edit eligible complaint
    resp = client.post(
        f"/citizen/reports/{r1_id}/edit",
        data={
            "title": "Updated pothole title",
            "description": "Updated description with more helpful details.",
            "category_id": str(c1_id),
            "address": "14 Main Road",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Updated pothole title" in resp.data

    # Filter citizen reports
    filtered = client.get("/citizen/reports?q=Updated")
    assert b"Updated pothole title" in filtered.data
    assert b"Flickering lamp" not in filtered.data

    # Cancel eligible complaint
    cancel = client.post(
        f"/citizen/reports/{r1_id}/cancel",
        data={"reason": "Issue was already fixed by crew."},
        follow_redirects=True,
    )
    assert cancel.status_code == 200
    assert b"Cancelled" in cancel.data

    # Editing or cancelling a cancelled complaint is blocked
    assert client.get(f"/citizen/reports/{r1_id}/edit").status_code == 409
    assert client.post(f"/citizen/reports/{r1_id}/cancel").status_code == 409


def test_admin_category_management_and_priority_audit(app):
    with app.app_context():
        admin_u = _user("a@example.com", "admin", "Admin")
        citizen = _user("c2@example.com", "citizen", "Citizen")
        cat = Category.query.first()
        c = Complaint(
            title="Blocked drain",
            description="Water pooling after rain near curb.",
            address="9 River Way",
            reporter=citizen,
            category=cat,
            status="under_review",
        )
        db.session.add(c)
        db.session.commit()
        cid = c.id
        cat_id = cat.id
        _ = admin_u

    client = app.test_client()
    _login(client, "a@example.com", "admin")

    # Create category
    resp = client.post(
        "/admin/categories",
        data={"name": "Park Hazards", "description": "Playground and park issues"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Park Hazards" in resp.data

    # Duplicate rejected
    dup = client.post("/admin/categories", data={"name": "park hazards"})
    assert dup.status_code == 409

    # Edit & toggle existing category
    with app.app_context():
        new_cat = Category.query.filter_by(name="Park Hazards").first()
        new_cat_id = new_cat.id
    client.post(
        f"/admin/categories/{new_cat_id}/edit",
        data={"name": "Parks & Playgrounds", "description": "Updated"},
        follow_redirects=True,
    )
    client.post(f"/admin/categories/{new_cat_id}/toggle", follow_redirects=True)
    with app.app_context():
        updated = db.session.get(Category, new_cat_id)
        assert updated.name == "Parks & Playgrounds"
        assert updated.is_active is False

    # Priority change creates private StatusHistory audit entry
    client.post(f"/admin/complaints/{cid}/priority", data={"priority": "critical"})
    with app.app_context():
        audit = StatusHistory.query.filter_by(complaint_id=cid).all()
        assert any("Critical" in (h.note or "") and h.is_public is False for h in audit)

    # Advanced unassigned filter and delayed sort
    list_resp = client.get(f"/admin/complaints?unassigned=1&sort=delayed&category={cat_id}")
    assert list_resp.status_code == 200
    assert b"Blocked drain" in list_resp.data


def test_maintenance_self_availability_and_workload_display(app):
    with app.app_context():
        _user("adm@example.com", "admin", "Admin")
        team_user = _user("crew@example.com", "maintenance_team", "Crew A")
        team = MaintenanceTeam(name="Crew A", email=team_user.email, user=team_user, is_active=True)
        db.session.add(team)
        db.session.commit()

    maint = app.test_client()
    _login(maint, "crew@example.com", "maintenance_team")
    maint.post("/maintenance/profile/availability", follow_redirects=True)

    with app.app_context():
        assert MaintenanceTeam.query.filter_by(name="Crew A").first().is_active is False

    admin = app.test_client()
    _login(admin, "adm@example.com", "admin")
    teams_page = admin.get("/admin/teams")
    assert teams_page.status_code == 200
    assert b"active" in teams_page.data
    assert b"resolved" in teams_page.data
