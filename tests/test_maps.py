from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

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
        SECRET_KEY = "test-secret-key-for-civiclens-map-tests"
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


def add_user(app, role, email=None):
    with app.app_context():
        user = User(
            full_name=f"Test {role.title()}",
            email=email or f"{role}@example.com",
            role=role,
        )
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.flush()
        team_id = None
        if role == "maintenance_team":
            team = MaintenanceTeam(
                name=f"{user.full_name} {user.id}",
                user=user,
                email=user.email,
            )
            db.session.add(team)
            db.session.flush()
            team_id = team.id
        db.session.commit()
        return user.id, team_id


def login(client, role, email=None):
    path = {
        "citizen": "/auth/citizen/login",
        "admin": "/auth/admin/login",
        "maintenance_team": "/auth/maintenance/login",
    }[role]
    return client.post(
        path,
        data={"email": email or f"{role}@example.com", "password": PASSWORD},
    )


def add_complaint(
    app,
    reporter_id,
    *,
    title,
    latitude=37.7749,
    longitude=-122.4194,
    status="submitted",
    priority="medium",
    category_name="Road Damage",
    created_at=None,
):
    with app.app_context():
        complaint = Complaint(
            title=title,
            description=f"Details for {title}.",
            address=f"Address for {title}.",
            latitude=latitude,
            longitude=longitude,
            status=status,
            priority=priority,
            category=Category.query.filter_by(name=category_name).one(),
            reporter_id=reporter_id,
            created_at=created_at
            or datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.session.add(complaint)
        db.session.commit()
        return complaint.id


def test_map_is_role_scoped_and_does_not_expose_private_complaint_data(app, client):
    citizen_id, _ = add_user(app, "citizen")
    other_citizen_id, _ = add_user(
        app, "citizen", email="another-citizen@example.com"
    )
    _admin_id, _ = add_user(app, "admin")
    _team_user_id, team_id = add_user(app, "maintenance_team")
    _other_team_user_id, other_team_id = add_user(
        app, "maintenance_team", email="other-team@example.com"
    )
    own_id = add_complaint(app, citizen_id, title="My report")
    other_id = add_complaint(app, other_citizen_id, title="Public report")
    no_coordinates_id = add_complaint(
        app,
        citizen_id,
        title="No location",
        latitude=None,
        longitude=None,
    )
    invalid_coordinates_id = add_complaint(
        app,
        citizen_id,
        title="Invalid location",
        latitude=91,
        longitude=0,
    )
    with app.app_context():
        db.session.add_all(
            [
                Assignment(complaint_id=own_id, team_id=team_id),
                Assignment(complaint_id=other_id, team_id=other_team_id),
            ]
        )
        db.session.commit()

    assert client.get("/api/complaints/map").status_code == 302
    assert login(client, "citizen").status_code == 302
    map_page = client.get("/map")
    citizen_map = client.get("/api/complaints/map")
    assert map_page.status_code == 200
    assert b"complaint-map-filters" in map_page.data
    assert citizen_map.status_code == 200
    assert citizen_map.headers["Cache-Control"] == "private, no-store"
    citizen_items = citizen_map.json["items"]
    assert {item["id"] for item in citizen_items} == {own_id, other_id}
    own_item = next(item for item in citizen_items if item["id"] == own_id)
    other_item = next(item for item in citizen_items if item["id"] == other_id)
    assert own_item["details_url"] == f"/citizen/reports/{own_id}"
    assert other_item["details_url"] is None
    for item in citizen_items:
        assert not {
            "address",
            "description",
            "reporter",
            "reporter_email",
            "phone",
        }.intersection(item)
    assert no_coordinates_id not in {item["id"] for item in citizen_items}
    assert invalid_coordinates_id not in {item["id"] for item in citizen_items}

    client.post("/auth/logout")
    login(client, "maintenance_team")
    maintenance_items = client.get("/api/complaints/map").json["items"]
    assert [item["id"] for item in maintenance_items] == [own_id]
    assert maintenance_items[0]["details_url"] == f"/maintenance/tasks/{own_id}"

    client.post("/auth/logout")
    login(client, "admin")
    admin_items = client.get("/api/complaints/map").json["items"]
    assert {item["id"] for item in admin_items} == {own_id, other_id}
    assert all(item["details_url"].startswith("/admin/complaints/") for item in admin_items)


def test_map_filters_and_invalid_filter_errors_are_database_backed(app, client):
    citizen_id, _ = add_user(app, "citizen")
    road_id = add_complaint(
        app,
        citizen_id,
        title="Older road report",
        status="submitted",
        priority="high",
        created_at=datetime.now(timezone.utc).replace(tzinfo=None)
        - timedelta(days=30),
    )
    recent_id = add_complaint(
        app,
        citizen_id,
        title="Recent water report",
        status="verified",
        priority="critical",
        category_name="Water Leakage",
    )
    with app.app_context():
        road_category_id = Category.query.filter_by(name="Road Damage").one().id
        water_category_id = Category.query.filter_by(name="Water Leakage").one().id

    login(client, "citizen")
    recent_start_date = (
        datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=3)
    ).date()
    by_category = client.get(f"/api/complaints/map?category={road_category_id}")
    by_status = client.get("/api/complaints/map?status=verified")
    by_priority = client.get("/api/complaints/map?priority=critical")
    by_date = client.get(
        f"/api/complaints/map?from_date={recent_start_date.isoformat()}"
    )
    combined = client.get(
        f"/api/complaints/map?category={water_category_id}&status=verified&priority=critical"
    )
    invalid_filter = client.get("/api/complaints/map?status=not-a-status")
    invalid_date = client.get("/api/complaints/map?from_date=not-a-date")
    invalid_category = client.get(
        "/api/complaints/map?category=999999999999999999999999999999"
    )
    reversed_dates = client.get(
        "/api/complaints/map?from_date=2026-06-08&to_date=2026-06-07"
    )
    maximum_date = client.get("/api/complaints/map?to_date=9999-12-31")

    assert [item["id"] for item in by_category.json["items"]] == [road_id]
    assert [item["id"] for item in by_status.json["items"]] == [recent_id]
    assert [item["id"] for item in by_priority.json["items"]] == [recent_id]
    assert [item["id"] for item in by_date.json["items"]] == [recent_id]
    assert [item["id"] for item in combined.json["items"]] == [recent_id]
    for response in (invalid_filter, invalid_date, invalid_category, reversed_dates):
        assert response.status_code == 400
        assert response.is_json
        assert response.json["error"]
    assert maximum_date.status_code == 200


def test_citizen_timeline_shares_only_approved_public_updates(app, client):
    citizen_id, _ = add_user(app, "citizen")
    admin_id, _ = add_user(app, "admin")
    team_user_id, team_id = add_user(app, "maintenance_team")
    complaint_id = add_complaint(
        app,
        citizen_id,
        title="Timeline report",
        status="resolved",
    )
    public_photo_id = None
    private_photo_id = None
    with app.app_context():
        complaint = db.session.get(Complaint, complaint_id)
        base_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            days=1
        )
        history = [
            StatusHistory(
                complaint=complaint,
                previous_status=None,
                new_status="submitted",
                note="Report received.",
                is_public=True,
                changed_by_user_id=citizen_id,
                created_at=base_time,
            ),
            StatusHistory(
                complaint=complaint,
                previous_status="submitted",
                new_status="under_review",
                note="Private review note.",
                is_public=False,
                changed_by_user_id=admin_id,
                created_at=base_time + timedelta(minutes=1),
            ),
            StatusHistory(
                complaint=complaint,
                previous_status="awaiting_admin_verification",
                new_status="resolved",
                note="Repair verified.",
                is_public=True,
                changed_by_user_id=admin_id,
                created_at=base_time + timedelta(minutes=5),
            ),
        ]
        assignment = Assignment(
            complaint=complaint,
            team_id=team_id,
            assigned_by_user_id=admin_id,
            assigned_at=base_time + timedelta(minutes=2),
        )
        db.session.add_all(history + [assignment])
        db.session.flush()
        public_update = TaskUpdate(
            assignment=assignment,
            submitted_by_user_id=team_user_id,
            update_type="progress",
            notes="Public progress update.",
            is_public=True,
            created_at=base_time + timedelta(minutes=3),
        )
        private_update = TaskUpdate(
            assignment=assignment,
            submitted_by_user_id=team_user_id,
            update_type="progress",
            notes="Private crew coordination note.",
            is_public=False,
            created_at=base_time + timedelta(minutes=4),
        )
        completion_update = TaskUpdate(
            assignment=assignment,
            submitted_by_user_id=team_user_id,
            update_type="completion_request",
            notes="Completion summary shared with the citizen.",
            is_public=True,
            review_status="approved",
            review_note="The repair was verified.",
            reviewed_by_user_id=admin_id,
            reviewed_at=base_time + timedelta(minutes=5),
            created_at=base_time + timedelta(minutes=4, seconds=30),
        )
        db.session.add_all([public_update, private_update, completion_update])
        db.session.flush()
        public_photo = TaskUpdatePhoto(
            task_update=public_update,
            filename="public-work.png",
        )
        private_photo = TaskUpdatePhoto(
            task_update=private_update,
            filename="private-work.png",
        )
        db.session.add_all([public_photo, private_photo])
        db.session.commit()
        public_photo_id = public_photo.id
        private_photo_id = private_photo.id
    upload_folder = Path(app.config["UPLOAD_FOLDER"])
    upload_folder.mkdir(parents=True, exist_ok=True)
    (upload_folder / "public-work.png").write_bytes(b"public photo")

    login(client, "citizen")
    detail = client.get(f"/citizen/reports/{complaint_id}")

    assert detail.status_code == 200
    assert b"Complaint submitted" in detail.data
    assert b"Complaint reviewed" in detail.data
    assert b"Public progress update." in detail.data
    assert b"Private review note." not in detail.data
    assert b"Private crew coordination note." not in detail.data
    assert b"Completion summary shared with the citizen." in detail.data
    assert b"The repair was verified." in detail.data
    assert detail.data.index(b"Public progress update.") < detail.data.index(
        b"Completion summary shared with the citizen."
    )
    assert client.get(
        f"/citizen/reports/{complaint_id}/updates/{public_photo_id}"
    ).status_code == 200
    assert client.get(
        f"/citizen/reports/{complaint_id}/updates/{private_photo_id}"
    ).status_code == 404
    add_user(app, "citizen", email="someone-else@example.com")
    client.post("/auth/logout")
    login(client, "citizen", email="someone-else@example.com")
    assert client.get(f"/citizen/reports/{complaint_id}").status_code == 404
    client.post("/auth/logout")
    login(client, "admin")
    admin_detail = client.get(f"/admin/complaints/{complaint_id}")
    assert admin_detail.status_code == 200
    assert b"Private review note." in admin_detail.data
    assert b"Private crew coordination note." in admin_detail.data
