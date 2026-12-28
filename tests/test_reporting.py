import io
import re
from pathlib import Path

import pytest
from PIL import Image

from civiclens import create_app
from civiclens.extensions import db
from civiclens.models import Category, Complaint, StatusHistory, User


@pytest.fixture
def app(tmp_path):
    class TestConfig:
        TESTING = True
        SECRET_KEY = "test-secret-key-for-civiclens-reporting-tests"
        SQLALCHEMY_DATABASE_URI = "sqlite://"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        WTF_CSRF_ENABLED = False
        SESSION_COOKIE_HTTPONLY = True
        SESSION_COOKIE_SAMESITE = "Lax"
        MAX_CONTENT_LENGTH = 6 * 1024 * 1024
        MAX_IMAGE_SIZE = 5 * 1024 * 1024
        UPLOAD_FOLDER = str(tmp_path / "uploads")

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        result = app.test_cli_runner().invoke(args=["upgrade-reporting-schema"])
        assert result.exit_code == 0, result.output
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def create_user(app, email="citizen@example.com"):
    with app.app_context():
        user = User(
            full_name="Civic Test Citizen",
            email=email,
            phone="5551234567",
            role="citizen",
        )
        user.set_password("a-strong-citizen-password")
        db.session.add(user)
        db.session.commit()
        return user.id


def login(client, email="citizen@example.com"):
    return client.post(
        "/auth/citizen/login",
        data={"email": email, "password": "a-strong-citizen-password"},
    )


def report_form_data(app, client, **overrides):
    form_response = client.get("/citizen/reports/new")
    assert form_response.status_code == 200
    token = re.search(
        rb'<input[^>]*name="submission_key"[^>]*value="([^"]+)"',
        form_response.data,
    )
    assert token is not None
    with app.app_context():
        category_id = Category.query.filter_by(name="Road Damage").one().id

    data = {
        "submission_key": token.group(1).decode("ascii"),
        "title": "Large pothole near the crossing",
        "description": "A deep pothole is making it difficult for people to cross safely.",
        "category_id": str(category_id),
        "address": "24 Oak Street, near the library",
        "latitude": "",
        "longitude": "",
    }
    data.update(overrides)
    return data


def image_file(image_format, extension):
    content = io.BytesIO()
    Image.new("RGB", (24, 16), color=(30, 90, 160)).save(
        content,
        format=image_format,
    )
    content.seek(0)
    return content, f"original-photo{extension}", f"image/{image_format.lower()}"


def test_reporting_pages_require_citizen_authentication(client):
    response = client.get("/citizen/reports/new")

    assert response.status_code == 302
    assert "/auth/portals" in response.headers["Location"]


def test_new_report_form_has_standard_categories_and_optional_location(app, client):
    create_user(app)
    login(client)

    response = client.get("/citizen/reports/new")

    assert response.status_code == 200
    for category in (
        "Road Damage",
        "Garbage Dumping",
        "Broken Streetlights",
        "Water Leakage",
        "Drainage Problems",
        "Public Facility Damage",
        "Other",
    ):
        assert category.encode() in response.data
    assert b"Device location is never requested" in response.data
    assert b"report-map" in response.data


def test_citizen_can_submit_report_and_view_confirmation_and_history(app, client):
    user_id = create_user(app)
    login(client)
    data = report_form_data(app, client, latitude="37.774900", longitude="-122.419400")

    response = client.post(
        "/citizen/reports/new",
        data=data,
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"was submitted successfully" in response.data
    assert b"CL-000001" in response.data
    assert b"Submitted" in response.data
    assert b"37.774900" in response.data
    with app.app_context():
        complaint = Complaint.query.one()
        assert complaint.reporter_id == user_id
        assert complaint.title == data["title"]
        assert complaint.category.name == "Road Damage"
        assert complaint.status == "submitted"
        assert complaint.image_filename is None
        assert len(complaint.status_history) == 1
        assert complaint.status_history[0].new_status == "submitted"
        assert complaint.status_history[0].changed_by_user_id == user_id


def test_replaying_a_successful_submission_does_not_create_a_duplicate(app, client):
    create_user(app)
    login(client)
    data = report_form_data(app, client)

    first = client.post("/citizen/reports/new", data=data)
    second = client.post("/citizen/reports/new", data=data)

    assert first.status_code == 302
    assert second.status_code == 302
    assert first.headers["Location"] == second.headers["Location"]
    with app.app_context():
        assert Complaint.query.count() == 1


@pytest.mark.parametrize(
    ("image_format", "extension"),
    [("JPEG", ".jpeg"), ("PNG", ".png"), ("WEBP", ".webp")],
)
def test_supported_photographs_are_reencoded_and_stored_privately(
    app, client, image_format, extension
):
    create_user(app)
    login(client)
    data = report_form_data(app, client)
    data["photo"] = image_file(image_format, extension)

    response = client.post("/citizen/reports/new", data=data, follow_redirects=True)

    assert response.status_code == 200
    with app.app_context():
        complaint = Complaint.query.one()
        assert complaint.image_filename.endswith(
            {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[image_format]
        )
        assert "original-photo" not in complaint.image_filename
        image_path = Path(app.config["UPLOAD_FOLDER"]) / complaint.image_filename
        with Image.open(image_path) as saved_image:
            assert saved_image.format == image_format
            assert saved_image.size == (24, 16)
        assert image_path.is_file()
        assert "static" not in image_path.parts


def test_unsupported_mismatched_and_oversized_files_are_rejected(app, client):
    create_user(app)
    login(client)

    unsupported = report_form_data(app, client)
    unsupported["photo"] = (io.BytesIO(b"not an image"), "report.svg", "image/svg+xml")
    response = client.post("/citizen/reports/new", data=unsupported)
    assert b"Choose a JPG, JPEG, PNG, or WEBP image" in response.data

    mismatched = report_form_data(app, client)
    mismatched["photo"] = (io.BytesIO(b"not a PNG"), "report.png", "image/png")
    response = client.post("/citizen/reports/new", data=mismatched)
    assert b"could not be read as a valid" in response.data

    oversized = report_form_data(app, client)
    oversized["photo"] = (
        io.BytesIO(b"x" * (5 * 1024 * 1024 + 1)),
        "large.png",
        "image/png",
    )
    response = client.post("/citizen/reports/new", data=oversized)
    assert b"5 MB or smaller" in response.data

    with app.app_context():
        assert Complaint.query.count() == 0


def test_report_validation_rejects_missing_fields_and_incomplete_coordinates(app, client):
    create_user(app)
    login(client)
    data = report_form_data(app, client)
    data.update({"title": "", "address": "", "latitude": "37.7", "longitude": ""})

    response = client.post("/citizen/reports/new", data=data)

    assert response.status_code == 200
    assert b"This field is required" in response.data
    assert b"Enter both map coordinates" in response.data

    invalid_values = report_form_data(
        app,
        client,
        category_id="999",
        latitude="100",
        longitude="-181",
    )
    invalid_response = client.post("/citizen/reports/new", data=invalid_values)
    assert invalid_response.status_code == 200
    assert b"valid choice" in invalid_response.data.lower()
    assert b"between -90 and 90" in invalid_response.data.lower()
    assert b"between -180 and 180" in invalid_response.data.lower()
    with app.app_context():
        assert Complaint.query.count() == 0


def test_reports_dashboard_statistics_and_detail_are_database_backed(app, client):
    user_id = create_user(app)
    login(client)
    for title in (
        "Submitted pothole report",
        "Report currently in progress",
        "Resolved streetlight report",
    ):
        data = report_form_data(app, client, title=title)
        response = client.post("/citizen/reports/new", data=data)
        assert response.status_code == 302

    with app.app_context():
        complaints = Complaint.query.order_by(Complaint.id).all()
        complaints[1].status = "in_progress"
        complaints[2].status = "resolved"
        db.session.commit()

    dashboard = client.get("/citizen/portal")
    reports = client.get("/citizen/reports")

    assert dashboard.status_code == 200
    assert b"Total reports" in dashboard.data
    assert b"In progress" in dashboard.data
    assert b"Resolved" in dashboard.data
    assert b"Submitted pothole report" in dashboard.data
    assert b"Resolved streetlight report" in reports.data

    with app.app_context():
        assert Complaint.query.filter_by(reporter_id=user_id).count() == 3


def test_reporting_schema_upgrade_preserves_existing_complaint_and_category(app):
    with app.app_context():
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
                    reporter_id INTEGER NOT NULL,
                    category_id INTEGER NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.exec_driver_sql(
                "INSERT INTO users "
                "(id, full_name, email, password_hash, role, is_active) "
                "VALUES (7, 'Existing Citizen', 'existing@example.com', "
                "'existing-hash', 'citizen', 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO categories (id, name, is_active) VALUES (42, 'Custom category', 1)"
            )
            connection.exec_driver_sql(
                """
                INSERT INTO complaints
                    (id, title, description, address, status, reporter_id, category_id)
                VALUES
                    (42, 'Existing road report', 'Existing complaint details',
                     '42 Existing Lane', 'submitted', 7, 42)
                """
            )

        result = app.test_cli_runner().invoke(args=["upgrade-reporting-schema"])

        assert result.exit_code == 0, result.output
        db.create_all()
        admin_result = app.test_cli_runner().invoke(args=["upgrade-admin-schema"])
        assert admin_result.exit_code == 0, admin_result.output
        existing = db.session.get(Complaint, 42)
        assert existing.title == "Existing road report"
        assert existing.category.name == "Custom category"
        assert existing.image_filename is None
        assert existing.submission_key is None
        assert Category.query.filter_by(name="Road Damage").one()
        assert Complaint.query.count() == 1


def test_citizens_cannot_view_another_citizens_report_or_photo(app, client):
    create_user(app, "owner@example.com")
    login(client, "owner@example.com")
    data = report_form_data(app, client)
    data["photo"] = image_file("PNG", ".png")
    client.post("/citizen/reports/new", data=data)
    with app.app_context():
        complaint_id = Complaint.query.one().id

    client.post("/auth/logout")
    create_user(app, "other@example.com")
    login(client, "other@example.com")

    other_reports = client.get("/citizen/reports")
    assert other_reports.status_code == 200
    assert b"Large pothole near the crossing" not in other_reports.data
    assert client.get(
        f"/citizen/reports/{complaint_id}"
    ).status_code == 404
    assert client.get(
        f"/citizen/reports/{complaint_id}/photo"
    ).status_code == 404

    client.post("/auth/logout")
    login(client, "owner@example.com")
    owner_photo = client.get(f"/citizen/reports/{complaint_id}/photo")
    assert owner_photo.status_code == 200
    assert owner_photo.mimetype == "image/png"
    assert owner_photo.headers["Cache-Control"] == "private, no-store"
