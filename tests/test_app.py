import pytest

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


@pytest.fixture
def app():
    class TestConfig:
        TESTING = True
        SECRET_KEY = "test-secret-key-for-phase-one-and-two-tests"
        SQLALCHEMY_DATABASE_URI = "sqlite://"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        WTF_CSRF_ENABLED = False

    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def test_homepage_renders_civic_lens_content(app):
    response = app.test_client().get("/")

    assert response.status_code == 200
    assert b"CivicLens" in response.data
    assert b"See what needs" in response.data
    assert b"From seeing a problem" in response.data


def test_database_models_create_and_link_foundation_records(app):
    with app.app_context():
        citizen = User(
            full_name="Jordan Lee",
            email="jordan@example.com",
            password_hash="not-a-real-hash",
        )
        category = Category(name="Street lighting")
        team = MaintenanceTeam(name="Public Works")
        db.session.add_all([citizen, category, team])
        db.session.flush()

        complaint = Complaint(
            title="Streetlight out",
            description="The light is not working.",
            address="10 Civic Lane",
            reporter=citizen,
            category=category,
        )
        assignment = Assignment(complaint=complaint, team=team)
        history = StatusHistory(
            complaint=complaint,
            previous_status=None,
            new_status="submitted",
            changed_by=citizen,
        )
        db.session.add_all([complaint, assignment, history])
        db.session.commit()

        saved_complaint = db.session.get(Complaint, complaint.id)
        assert saved_complaint.status == "submitted"
        assert saved_complaint.reporter.email == "jordan@example.com"
        assert saved_complaint.category.name == "Street lighting"
        assert saved_complaint.assignments[0].team.name == "Public Works"
        assert saved_complaint.status_history[0].new_status == "submitted"
