import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
    User,
)


PASSWORD = "a-strong-user-password"


@pytest.fixture
def app(tmp_path):
    class TestConfig:
        TESTING = True
        SECRET_KEY = "test-secret-key-for-civiclens-admin-tests"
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


def add_user(app, role, email=None, full_name=None):
    with app.app_context():
        user = User(
            full_name=full_name or f"Test {role.replace('_', ' ').title()}",
            email=email or f"{role}@example.com",
            phone="555 123 4567",
            role=role,
        )
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()
        return user.id


def sign_in(client, role, email=None):
    login_path = {
        "citizen": "/auth/citizen/login",
        "admin": "/auth/admin/login",
        "maintenance_team": "/auth/maintenance/login",
    }[role]
    return client.post(
        login_path,
        data={"email": email or f"{role}@example.com", "password": PASSWORD},
    )


def create_complaint(
    app,
    status="submitted",
    title="Pothole at Oak Street",
    address="Oak Street near the library",
    category_name="Road Damage",
):
    with app.app_context():
        reporter = User.query.filter_by(role="citizen").first()
        if reporter is None:
            reporter = User(
                full_name="Jordan Citizen",
                email=f"citizen-{Complaint.query.count()}@example.com",
                password_hash="not-used-for-this-test",
                role="citizen",
            )
            db.session.add(reporter)
        category = Category.query.filter_by(name=category_name).one()
        complaint = Complaint(
            title=title,
            description="A deep pothole is damaging vehicles and needs attention.",
            address=address,
            reporter=reporter,
            category=category,
            status=status,
        )
        db.session.add(complaint)
        db.session.flush()
        db.session.add(
            StatusHistory(
                complaint=complaint,
                previous_status=None,
                new_status=status,
                note="Complaint submitted by citizen.",
                changed_by=reporter,
            )
        )
        db.session.commit()
        return complaint.id


def create_maintenance_account(client, full_name="Morgan Technician"):
    return client.post(
        "/admin/maintenance-accounts/new",
        data={
            "full_name": full_name,
            "email": "morgan@example.com",
            "phone": "555 222 3333",
            "category_id": "1",
            "password": "a-strong-maintenance-password",
            "confirm_password": "a-strong-maintenance-password",
        },
        follow_redirects=True,
    )


def test_only_admin_can_access_management_routes(app, client):
    add_user(app, "citizen")
    add_user(app, "maintenance_team")
    complaint_id = create_complaint(app)
    protected_paths = [
        "/admin/dashboard",
        "/admin/complaints",
        "/admin/verification",
        f"/admin/complaints/{complaint_id}",
        "/admin/teams",
        "/admin/assignments",
        "/admin/analytics",
        "/admin/profile",
    ]

    for role in ("citizen", "maintenance_team"):
        sign_in(client, role)
        for path in protected_paths:
            assert client.get(path).status_code == 403
        assert (
            client.post(
                f"/admin/complaints/{complaint_id}/priority",
                data={"priority": "critical"},
            ).status_code
            == 403
        )
        client.post("/auth/logout")


def test_admin_dashboard_uses_real_status_and_category_counts(app, client):
    add_user(app, "admin")
    statuses = (
        "submitted",
        "under_review",
        "verified",
        "assigned",
        "in_progress",
        "completed",
        "resolved",
        "rejected",
    )
    for status in statuses:
        create_complaint(app, status=status, title=f"Report in {status}")
    sign_in(client, "admin")

    response = client.get("/admin/dashboard")

    assert response.status_code == 200
    assert b"Recent complaints" in response.data
    assert b"By category" in response.data
    assert b"Road Damage" in response.data
    card_counts = [
        int(value)
        for value in re.findall(
            rb'<article class="admin-stat-card[^"]*">.*?<strong>(\d+)</strong>',
            response.data,
            re.DOTALL,
        )
    ]
    assert card_counts == [8, 1, 1, 1, 1, 1, 0, 2, 1, 0]
    assert client.get("/admin/analytics").status_code == 200


def test_admin_can_find_unresolved_complaints_older_than_configured_threshold(
    app, client
):
    add_user(app, "admin")
    delayed_id = create_complaint(app, title="Delayed road report")
    recent_id = create_complaint(app, title="Recent road report")
    resolved_id = create_complaint(
        app,
        status="resolved",
        title="Old resolved report",
    )
    with app.app_context():
        delayed = db.session.get(Complaint, delayed_id)
        delayed.created_at = datetime.now(timezone.utc).replace(
            tzinfo=None
        ) - timedelta(days=15)
        resolved = db.session.get(Complaint, resolved_id)
        resolved.created_at = datetime.now(timezone.utc).replace(
            tzinfo=None
        ) - timedelta(days=30)
        db.session.commit()
    sign_in(client, "admin")

    dashboard = client.get("/admin/dashboard")
    delayed_reports = client.get("/admin/complaints?delayed=1")
    invalid_filter = client.get("/admin/complaints?delayed=yes")

    assert b"Delayed reports" in dashboard.data
    assert b">1</strong>" in dashboard.data
    assert b"Delayed road report" in delayed_reports.data
    assert b"Recent road report" not in delayed_reports.data
    assert b"Old resolved report" not in delayed_reports.data
    assert invalid_filter.status_code == 400


def test_admin_can_search_filter_and_open_citizen_complaints(app, client):
    add_user(app, "admin")
    complaint_id = create_complaint(
        app,
        title="Broken road surface by the library",
    )
    create_complaint(
        app,
        status="under_review",
        title="Drainage by the park",
        address="Park Lane near the footbridge",
    )
    sign_in(client, "admin")

    results = client.get("/admin/complaints?q=library")
    filtered = client.get("/admin/complaints?status=under_review")
    detail = client.get(f"/admin/complaints/{complaint_id}")

    assert results.status_code == 200
    assert b"Broken road surface by the library" in results.data
    assert b"Drainage by the park" not in results.data
    assert filtered.status_code == 200
    assert b"Drainage by the park" in filtered.data
    assert b"Broken road surface by the library" not in filtered.data
    assert detail.status_code == 200
    assert b"Jordan Citizen" in detail.data
    assert b"A deep pothole is damaging vehicles" in detail.data
    assert client.get("/admin/complaints?status=not-a-status").status_code == 400


def test_admin_status_verification_and_rejection_are_audited(app, client):
    admin_id = add_user(app, "admin")
    complaint_id = create_complaint(app)
    sign_in(client, "admin")

    under_review = client.post(
        f"/admin/complaints/{complaint_id}/status",
        data={"status": "under_review", "reason": "Initial review started."},
    )
    verified = client.post(
        f"/admin/complaints/{complaint_id}/status",
        data={"status": "verified", "reason": "Evidence confirms the issue."},
    )
    missing_reason = client.post(
        f"/admin/complaints/{complaint_id}/status",
        data={"status": "rejected", "reason": ""},
        follow_redirects=True,
    )
    assert b"Enter a reason before rejecting this complaint." in missing_reason.data
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        assert complaint.status == "verified"
        assert len(complaint.status_history) == 3

    rejected = client.post(
        f"/admin/complaints/{complaint_id}/status",
        data={"status": "rejected", "reason": "This report duplicates CL-000010."},
        follow_redirects=True,
    )

    assert under_review.status_code == 302
    assert verified.status_code == 302
    assert missing_reason.status_code == 200
    assert rejected.status_code == 200
    assert b"Rejected" in rejected.data
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        assert complaint.status == "rejected"
        assert [entry.new_status for entry in complaint.status_history] == [
            "submitted",
            "under_review",
            "verified",
            "rejected",
        ]
        assert complaint.status_history[-1].note == "This report duplicates CL-000010."
        assert complaint.status_history[-1].changed_by_user_id == admin_id


def test_priority_is_validated_and_saved(app, client):
    add_user(app, "admin")
    complaint_id = create_complaint(app)
    sign_in(client, "admin")

    response = client.post(
        f"/admin/complaints/{complaint_id}/priority",
        data={"priority": "critical"},
    )
    invalid_response = client.post(
        f"/admin/complaints/{complaint_id}/priority",
        data={"priority": "urgent"},
    )

    assert response.status_code == 302
    assert invalid_response.status_code == 302
    with app.app_context():
        assert db.session.get(Complaint, complaint_id).priority == "critical"


def test_assignment_requires_verified_complaint_and_records_team_and_notes(app, client):
    admin_id = add_user(app, "admin")
    submitted_id = create_complaint(app, title="Unverified report")
    verified_id = create_complaint(app, status="verified", title="Verified report")
    sign_in(client, "admin")
    account_response = create_maintenance_account(client)
    with app.app_context():
        team = MaintenanceTeam.query.filter_by(email="morgan@example.com").one()
        assert team.user.role == "maintenance_team"
        assert team.specialization.name == "Road Damage"
        team_id = team.id

    denied = client.post(
        f"/admin/complaints/{submitted_id}/assign",
        data={"team_id": team_id, "notes": "Please inspect."},
    )
    assigned = client.post(
        f"/admin/complaints/{verified_id}/assign",
        data={"team_id": team_id, "notes": "Please bring safety cones."},
        follow_redirects=True,
    )
    assignment_page = client.get("/admin/assignments")
    teams_page = client.get("/admin/teams")

    assert b"The maintenance account has been created." in account_response.data
    assert denied.status_code == 409
    assert assigned.status_code == 200
    assert b"Please bring safety cones." in assigned.data
    assert b"Assignments" in assignment_page.data
    assert b"Morgan Technician" in teams_page.data
    with app.app_context():
        complaint = db.session.get(Complaint, verified_id)
        assignment = Assignment.query.filter_by(complaint_id=verified_id).one()
        assert complaint.status == "assigned"
        assert assignment.team_id == team_id
        assert assignment.assigned_by_user_id == admin_id
        assert assignment.notes == "Please bring safety cones."
        assert assignment.assigned_at is not None
        assert complaint.status_history[-1].new_status == "assigned"
        assert complaint.status_history[-1].changed_by_user_id == admin_id


def test_admin_can_view_private_report_photo(app, client):
    add_user(app, "admin")
    complaint_id = create_complaint(app)
    image = io.BytesIO()
    Image.new("RGB", (20, 12), color=(30, 80, 140)).save(image, format="PNG")
    image_path = Path(app.config["UPLOAD_FOLDER"]) / "admin-visible.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(image.getvalue())
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        complaint.image_filename = image_path.name
        db.session.commit()
    sign_in(client, "admin")

    detail = client.get(f"/admin/complaints/{complaint_id}")
    photo = client.get(f"/citizen/reports/{complaint_id}/photo")

    assert detail.status_code == 200
    assert b"admin-visible.png" not in detail.data
    assert photo.status_code == 200
    assert photo.mimetype == "image/png"
    assert photo.headers["Cache-Control"] == "private, no-store"


def test_admin_profile_and_team_availability_are_functional(app, client):
    add_user(app, "admin")
    sign_in(client, "admin")
    create_maintenance_account(client)
    with app.app_context():
        team = MaintenanceTeam.query.filter_by(email="morgan@example.com").one()
        team_id = team.id

    profile = client.post(
        "/admin/profile",
        data={"full_name": "Civic Administrator", "phone": "555 987 6543"},
        follow_redirects=True,
    )
    availability = client.post(
        f"/admin/teams/{team_id}/availability",
        data={},
        follow_redirects=True,
    )

    assert b"Your profile has been updated." in profile.data
    assert b"is now unavailable for assignments" in availability.data
    with app.app_context():
        assert User.query.filter_by(role="admin").one().full_name == "Civic Administrator"
        assert db.session.get(MaintenanceTeam, team_id).is_active is False


def test_admin_schema_upgrade_preserves_legacy_records_and_links_accounts(app):
    with app.app_context():
        db.session.remove()
        db.drop_all()
        with db.engine.begin() as connection:
            connection.exec_driver_sql(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    full_name VARCHAR(120) NOT NULL,
                    email VARCHAR(254) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    role VARCHAR(32) NOT NULL,
                    is_active BOOLEAN NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    phone VARCHAR(30)
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE categories (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(80) NOT NULL UNIQUE,
                    description TEXT,
                    is_active BOOLEAN NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE maintenance_teams (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(120) NOT NULL UNIQUE,
                    email VARCHAR(254) UNIQUE,
                    phone VARCHAR(30),
                    is_active BOOLEAN NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE complaints (
                    id INTEGER PRIMARY KEY,
                    title VARCHAR(160) NOT NULL,
                    description TEXT NOT NULL,
                    address VARCHAR(255) NOT NULL,
                    latitude FLOAT,
                    longitude FLOAT,
                    status VARCHAR(32) NOT NULL CHECK (
                        status IN ('submitted', 'under_review', 'in_progress', 'resolved', 'rejected')
                    ),
                    reporter_id INTEGER NOT NULL REFERENCES users(id),
                    category_id INTEGER NOT NULL REFERENCES categories(id),
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    image_filename VARCHAR(80),
                    submission_key VARCHAR(64)
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE status_history (
                    id INTEGER PRIMARY KEY,
                    complaint_id INTEGER NOT NULL REFERENCES complaints(id),
                    previous_status VARCHAR(32) CHECK (
                        previous_status IS NULL OR previous_status IN (
                            'submitted', 'under_review', 'in_progress', 'resolved', 'rejected'
                        )
                    ),
                    new_status VARCHAR(32) NOT NULL CHECK (
                        new_status IN ('submitted', 'under_review', 'in_progress', 'resolved', 'rejected')
                    ),
                    note TEXT,
                    changed_by_user_id INTEGER REFERENCES users(id),
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE assignments (
                    id INTEGER PRIMARY KEY,
                    complaint_id INTEGER NOT NULL REFERENCES complaints(id),
                    team_id INTEGER NOT NULL REFERENCES maintenance_teams(id),
                    assigned_by_user_id INTEGER REFERENCES users(id),
                    notes TEXT,
                    assigned_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_complaints_status ON complaints(status)"
            )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX uq_complaints_submission_key "
                "ON complaints(submission_key)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_status_history_complaint_id "
                "ON status_history(complaint_id)"
            )
            connection.exec_driver_sql(
                "INSERT INTO users (id, full_name, email, password_hash, role, is_active) "
                "VALUES (1, 'Existing Citizen', 'citizen@example.com', 'hash', 'citizen', 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO users (id, full_name, email, password_hash, role, is_active) "
                "VALUES (2, 'Existing Technician', 'tech@example.com', 'hash', "
                "'maintenance_team', 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO categories (id, name, is_active) "
                "VALUES (42, 'Existing category', 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO complaints (id, title, description, address, status, "
                "reporter_id, category_id) VALUES "
                "(42, 'Existing pothole', 'Existing report details', "
                "'42 Existing Lane', 'submitted', 1, 42)"
            )
            connection.exec_driver_sql(
                "INSERT INTO status_history (id, complaint_id, new_status, note, "
                "changed_by_user_id) VALUES "
                "(52, 42, 'submitted', 'Original history entry', 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO maintenance_teams (id, name, email, is_active) "
                "VALUES (62, 'Existing Works Team', 'works@example.com', 1)"
            )

        runner = app.test_cli_runner()
        result = runner.invoke(args=["upgrade-admin-schema"])
        assert result.exit_code == 0, result.output
        maintenance_upgrade = runner.invoke(args=["upgrade-maintenance-schema"])
        assert maintenance_upgrade.exit_code == 0, maintenance_upgrade.output
        complaint = db.session.get(Complaint, 42)
        complaint.status = "verified"
        db.session.add(
            StatusHistory(
                complaint=complaint,
                previous_status="submitted",
                new_status="verified",
                note="Verified after schema upgrade.",
                changed_by_user_id=1,
            )
        )
        db.session.commit()
        repeat = runner.invoke(args=["upgrade-admin-schema"])
        assert repeat.exit_code == 0, repeat.output
        repeat_maintenance = runner.invoke(args=["upgrade-maintenance-schema"])
        assert repeat_maintenance.exit_code == 0, repeat_maintenance.output

        complaint = db.session.get(Complaint, 42)
        linked_team = MaintenanceTeam.query.filter_by(user_id=2).one()
        existing_team = db.session.get(MaintenanceTeam, 62)
        assert complaint.title == "Existing pothole"
        assert complaint.status == "verified"
        assert complaint.priority == "medium"
        assert complaint.status_history[0].note == "Original history entry"
        assert complaint.status_history[0].is_public is False
        assert complaint.status_history[-1].new_status == "verified"
        assert linked_team.name == "Existing Technician"
        assert existing_team.name == "Existing Works Team"
        assert Complaint.query.count() == 1
        assert MaintenanceTeam.query.count() == 2

        foreign_key_errors = db.session.execute(
            db.text("PRAGMA foreign_key_check")
        ).all()
        assert foreign_key_errors == []
        index_names = {
            row[1]
            for row in db.session.execute(
                db.text("PRAGMA index_list(complaints)")
            ).all()
        }
        assert "ix_complaints_status" in index_names
        assert "uq_complaints_submission_key" in index_names
        assert "ix_complaints_coordinates" in index_names
        assert "ix_complaints_map_filters" in index_names
        history_indexes = {
            row[1]
            for row in db.session.execute(
                db.text("PRAGMA index_list(status_history)")
            ).all()
        }
        assert "ix_status_history_complaint_created" in history_indexes


def test_admin_team_account_creation_does_not_create_duplicate_on_conflict(app, client):
    add_user(app, "admin")
    sign_in(client, "admin")
    first = create_maintenance_account(client)
    duplicate = client.post(
        "/admin/maintenance-accounts/new",
        data={
            "full_name": "Morgan Technician",
            "email": "morgan@example.com",
            "phone": "555 222 3333",
            "category_id": "1",
            "password": "a-strong-maintenance-password",
            "confirm_password": "a-strong-maintenance-password",
        },
    )

    assert b"The maintenance account has been created." in first.data
    assert duplicate.status_code == 409
    with app.app_context():
        assert User.query.filter_by(email="morgan@example.com").count() == 1
        assert MaintenanceTeam.query.filter_by(email="morgan@example.com").count() == 1


def test_admin_assignment_respects_team_specialization(app, client):
    add_user(app, "admin")
    complaint_id = create_complaint(
        app,
        status="verified",
        title="Water leak by the library",
        category_name="Water Leakage",
    )
    sign_in(client, "admin")
    create_maintenance_account(client)
    with app.app_context():
        team = MaintenanceTeam.query.filter_by(email="morgan@example.com").one()
        team_id = team.id

    assignment = client.post(
        f"/admin/complaints/{complaint_id}/assign",
        data={"team_id": team_id, "notes": "Wrong specialization."},
        follow_redirects=True,
    )

    assert b"Choose an available team" in assignment.data
    with app.app_context():
        assert db.session.get(Complaint, complaint_id).status == "verified"
        assert Assignment.query.filter_by(complaint_id=complaint_id).count() == 0
