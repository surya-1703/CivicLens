import io

import pytest
from PIL import Image

from civiclens import create_app
from civiclens.extensions import db
from civiclens.models import (
    Assignment,
    Category,
    Complaint,
    MaintenanceTeam,
    StatusHistory,
    TaskUpdate,
    TaskUpdatePhoto,
    User,
)


PASSWORD = "a-strong-user-password"


@pytest.fixture
def app(tmp_path):
    class TestConfig:
        TESTING = True
        SECRET_KEY = "test-secret-key-for-civiclens-maintenance"
        SQLALCHEMY_DATABASE_URI = "sqlite://"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        WTF_CSRF_ENABLED = False
        UPLOAD_FOLDER = str(tmp_path / "uploads")
        MAX_CONTENT_LENGTH = 6 * 1024 * 1024
        MAX_IMAGE_SIZE = 5 * 1024 * 1024

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        for command in (
            "upgrade-reporting-schema",
            "upgrade-admin-schema",
            "upgrade-maintenance-schema",
        ):
            result = app.test_cli_runner().invoke(args=[command])
            assert result.exit_code == 0, result.output
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def add_user(app, role, email=None, name=None):
    with app.app_context():
        user = User(
            full_name=name or f"Test {role.replace('_', ' ').title()}",
            email=email or f"{role}@example.com",
            phone="555 123 4567",
            role=role,
        )
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.flush()
        team = None
        if role == "maintenance_team":
            team = MaintenanceTeam(
                name=user.full_name,
                email=user.email,
                phone=user.phone,
                user=user,
            )
            db.session.add(team)
        db.session.commit()
        return user.id, team.id if team else None


def create_assigned_complaint(app, team_id, title="Pothole at Oak Street"):
    with app.app_context():
        citizen = User(
            full_name="Jordan Citizen",
            email=f"citizen-{Complaint.query.count()}@example.com",
            password_hash="unused-test-password",
            role="citizen",
        )
        category = Category.query.filter_by(name="Road Damage").one()
        complaint = Complaint(
            title=title,
            description="A deep pothole is damaging vehicles and needs attention.",
            address="Oak Street near the library",
            reporter=citizen,
            category=category,
            status="assigned",
        )
        db.session.add_all([citizen, complaint])
        db.session.flush()
        assignment = Assignment(
            complaint=complaint,
            team_id=team_id,
            notes="Bring cones and check the drainage nearby.",
        )
        db.session.add_all(
            [
                assignment,
                StatusHistory(
                    complaint=complaint,
                    previous_status="verified",
                    new_status="assigned",
                    note="Assigned by administrator.",
                    changed_by_user_id=None,
                ),
            ]
        )
        db.session.commit()
        return complaint.id


def sign_in(client, role, email=None, password=PASSWORD):
    path = {
        "admin": "/auth/admin/login",
        "maintenance_team": "/auth/maintenance/login",
    }[role]
    return client.post(
        path,
        data={"email": email or f"{role}@example.com", "password": password},
    )


def png_upload(name="work.png", color=(40, 100, 160)):
    image = io.BytesIO()
    Image.new("RGB", (24, 16), color=color).save(image, format="PNG")
    image.seek(0)
    return image, name


def test_team_dashboard_tasks_and_task_details_are_scoped(app, client):
    _user_id, team_id = add_user(app, "maintenance_team")
    other_user_id, other_team_id = add_user(
        app,
        "maintenance_team",
        email="other-team@example.com",
        name="Other Technician",
    )
    complaint_id = create_assigned_complaint(app, team_id)
    other_complaint_id = create_assigned_complaint(
        app,
        other_team_id,
        title="Different team's report",
    )
    sign_in(client, "maintenance_team")

    dashboard = client.get("/maintenance/dashboard")
    task_list = client.get("/maintenance/tasks")
    detail = client.get(f"/maintenance/tasks/{complaint_id}")
    private_detail = client.get(f"/maintenance/tasks/{other_complaint_id}")

    assert dashboard.status_code == 200
    assert b"Total assigned tasks" in dashboard.data
    assert task_list.status_code == 200
    assert b"Pothole at Oak Street" in task_list.data
    assert b"Different team's report" not in task_list.data
    assert detail.status_code == 200
    assert b"Bring cones" in detail.data
    assert private_detail.status_code == 404
    with app.app_context():
        assert db.session.get(User, other_user_id).maintenance_team.id == other_team_id


def test_maintenance_lifecycle_requires_admin_completion_verification(app, client):
    _team_user_id, team_id = add_user(app, "maintenance_team")
    admin_id, _ = add_user(app, "admin")
    complaint_id = create_assigned_complaint(app, team_id)
    sign_in(client, "maintenance_team")

    invalid_start = client.post(f"/maintenance/tasks/{complaint_id}/start")
    accepted = client.post(f"/maintenance/tasks/{complaint_id}/accept")
    started = client.post(f"/maintenance/tasks/{complaint_id}/start")
    progress = client.post(
        f"/maintenance/tasks/{complaint_id}/progress",
        data={
            "notes": "Removed loose debris and prepared the road surface.",
            "photos": [png_upload()],
        },
    )
    completion = client.post(
        f"/maintenance/tasks/{complaint_id}/completion-request",
        data={
            "notes": "Filled and compacted the pothole; site is safe for traffic.",
            "photos": [png_upload("finished.png", (20, 130, 70))],
        },
    )
    forbidden_admin_access = client.get("/admin/completion-requests")
    forbidden_admin_change = client.post(
        f"/admin/complaints/{complaint_id}/status",
        data={"status": "resolved", "reason": "Should not resolve directly."},
    )

    assert accepted.status_code == 302
    assert invalid_start.status_code == 409
    assert started.status_code == 302
    assert progress.status_code == 302
    assert completion.status_code == 302
    assert forbidden_admin_access.status_code == 403
    assert forbidden_admin_change.status_code == 403
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        assert complaint.status == "awaiting_admin_verification"
        assert [entry.new_status for entry in complaint.status_history] == [
            "assigned",
            "accepted",
            "in_progress",
            "awaiting_admin_verification",
        ]
        updates = TaskUpdate.query.order_by(TaskUpdate.id).all()
        assert [update.update_type for update in updates] == [
            "progress",
            "completion_request",
        ]
        assert all(len(update.photos) == 1 for update in updates)
        assert updates[1].review_status == "pending"

    client.post("/auth/logout")
    sign_in(client, "admin")
    queue = client.get("/admin/completion-requests")
    direct_resolution = client.post(
        f"/admin/complaints/{complaint_id}/status",
        data={"status": "resolved", "reason": "Direct status changes are blocked."},
    )
    with app.app_context():
        assert db.session.get(Complaint, complaint_id).status == (
            "awaiting_admin_verification"
        )
    approval = client.post(
        f"/admin/completion-requests/{updates[1].id}/review",
        data={"decision": "approve", "reason": "Repair photos verified."},
        follow_redirects=True,
    )

    assert queue.status_code == 200
    assert b"filled and compacted" in queue.data.lower()
    assert b"finished.png" not in queue.data
    assert direct_resolution.status_code == 302
    assert b"Completion approved; the complaint is resolved." in approval.data
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        completion_update = db.session.get(TaskUpdate, updates[1].id)
        assert complaint.status == "resolved"
        assert completion_update.review_status == "approved"
        assert completion_update.reviewed_by_user_id == admin_id
        assert complaint.status_history[-1].changed_by_user_id == admin_id


def test_admin_can_return_completion_request_with_reason(app, client):
    team_user_id, team_id = add_user(app, "maintenance_team")
    _admin_id, _ = add_user(app, "admin")
    complaint_id = create_assigned_complaint(app, team_id)
    sign_in(client, "maintenance_team")
    client.post(f"/maintenance/tasks/{complaint_id}/accept")
    client.post(f"/maintenance/tasks/{complaint_id}/start")
    client.post(
        f"/maintenance/tasks/{complaint_id}/completion-request",
        data={"notes": "Initial repair is complete."},
    )
    with app.app_context():
        update_id = TaskUpdate.query.filter_by(
            update_type="completion_request"
        ).one().id
    client.post("/auth/logout")
    sign_in(client, "admin")

    missing_reason = client.post(
        f"/admin/completion-requests/{update_id}/review",
        data={"decision": "return", "reason": ""},
        follow_redirects=True,
    )
    returned = client.post(
        f"/admin/completion-requests/{update_id}/review",
        data={"decision": "return", "reason": "Please attach a clear after photo."},
        follow_redirects=True,
    )

    assert b"Enter a reason when returning a task." in missing_reason.data
    assert b"returned to the team for further work" in returned.data
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        update = db.session.get(TaskUpdate, update_id)
        assert complaint.status == "in_progress"
        assert update.review_status == "returned"
        assert update.review_note == "Please attach a clear after photo."
        assert team_user_id is not None


def test_private_task_photos_and_upload_validation(app, client):
    _team_user_id, team_id = add_user(app, "maintenance_team")
    _other_user_id, other_team_id = add_user(
        app,
        "maintenance_team",
        email="other-team@example.com",
        name="Other Technician",
    )
    complaint_id = create_assigned_complaint(app, team_id)
    other_complaint_id = create_assigned_complaint(app, other_team_id, title="Other")
    sign_in(client, "maintenance_team")
    client.post(f"/maintenance/tasks/{complaint_id}/accept")
    client.post(f"/maintenance/tasks/{complaint_id}/start")
    client.post(
        f"/maintenance/tasks/{complaint_id}/progress",
        data={
            "notes": "Inspected and cleared the debris.",
            "photos": [png_upload()],
        },
    )
    with app.app_context():
        photo_id = db.session.query(TaskUpdatePhoto.id).one()[0]

    private_photo = client.get(f"/maintenance/task-photos/{photo_id}")
    private_other_task = client.get(
        f"/maintenance/tasks/{other_complaint_id}/original-photo"
    )
    invalid_upload = client.post(
        f"/maintenance/tasks/{complaint_id}/progress",
        data={
            "notes": "Tried to attach an unsafe file.",
            "photos": [(io.BytesIO(b"not an image"), "unsafe.exe")],
        },
        follow_redirects=True,
    )

    assert private_photo.status_code == 200
    assert private_photo.mimetype == "image/png"
    assert private_photo.headers["Cache-Control"] == "private, no-store"
    assert private_other_task.status_code == 404
    assert b"Choose a JPG, JPEG, PNG, or WEBP image." in invalid_upload.data
    with app.app_context():
        assert TaskUpdate.query.count() == 1


def test_admin_team_access_controls_and_password_reset(app, client):
    admin_id, _ = add_user(app, "admin")
    _team_user_id, team_id = add_user(app, "maintenance_team")
    admin_login = sign_in(client, "admin")
    assert admin_login.status_code == 302
    assert admin_login.headers["Location"].endswith("/admin/portal")
    assert client.get("/admin/teams").status_code == 200

    reset = client.post(
        f"/admin/teams/{team_id}/password",
        data={
            "password": "a-new-secure-maintenance-password",
            "confirm_password": "a-new-secure-maintenance-password",
        },
        follow_redirects=True,
    )
    deactivate = client.post(
        f"/admin/teams/{team_id}/account",
        data={},
        follow_redirects=True,
    )
    client.post("/auth/logout")
    inactive_login = sign_in(
        client,
        "maintenance_team",
        password="a-new-secure-maintenance-password",
    )
    client.post("/auth/logout")
    sign_in(client, "admin")
    activate = client.post(
        f"/admin/teams/{team_id}/account",
        data={},
        follow_redirects=True,
    )

    assert b"password has been reset" in reset.data
    assert b"login is now inactive" in deactivate.data
    assert b"login is now active" in activate.data
    assert inactive_login.status_code == 200
    assert b"account is currently inactive" in inactive_login.data
    client.post("/auth/logout")
    assert sign_in(
        client,
        "maintenance_team",
        password="a-new-secure-maintenance-password",
    ).status_code == 302
    with app.app_context():
        team = db.session.get(MaintenanceTeam, team_id)
        assert team.user.check_password("a-new-secure-maintenance-password")
        assert team.user.is_active is True
        assert team.user.role == "maintenance_team"
        assert db.session.get(User, admin_id).role == "admin"


def test_maintenance_schema_upgrade_is_idempotent_and_preserves_work(app):
    _team_user_id, team_id = add_user(app, "maintenance_team")
    complaint_id = create_assigned_complaint(app, team_id)
    with app.app_context():
        result = app.test_cli_runner().invoke(
            args=["upgrade-maintenance-schema"]
        )
        assert result.exit_code == 0, result.output
        assert db.session.get(Complaint, complaint_id).status == "assigned"
        assert Assignment.query.filter_by(complaint_id=complaint_id).count() == 1
        assert db.session.get(MaintenanceTeam, team_id).user is not None
