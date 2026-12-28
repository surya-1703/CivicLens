import pytest

from civiclens import create_app
from civiclens.extensions import db
from civiclens.models import MaintenanceTeam, User


@pytest.fixture
def app():
    class TestConfig:
        TESTING = True
        SECRET_KEY = "test-secret-key-for-civiclens-auth-tests-32-bytes"
        SQLALCHEMY_DATABASE_URI = "sqlite://"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        WTF_CSRF_ENABLED = False
        SESSION_COOKIE_HTTPONLY = True
        SESSION_COOKIE_SAMESITE = "Lax"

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


def registration_data(**overrides):
    data = {
        "full_name": "Jordan Lee",
        "email": "Jordan@example.com",
        "phone": "+1 (555) 123-4567",
        "password": "a-strong-citizen-password",
        "confirm_password": "a-strong-citizen-password",
    }
    data.update(overrides)
    return data


def add_user(app, email, role, password="a-strong-user-password"):
    with app.app_context():
        user = User(
            full_name=f"{role.title()} User",
            email=email,
            role=role,
            phone="5551234567",
        )
        user.set_password(password)
        db.session.add(user)
        if role == "maintenance_team":
            db.session.flush()
            db.session.add(
                MaintenanceTeam(
                    name=user.full_name,
                    email=user.email,
                    phone=user.phone,
                    user=user,
                )
            )
        db.session.commit()
        return user.id


def login(client, email, password="a-strong-user-password", role="citizen"):
    routes = {
        "citizen": "/auth/citizen/login",
        "admin": "/auth/admin/login",
        "maintenance_team": "/auth/maintenance/login",
    }
    return client.post(
        routes[role],
        data={"email": email, "password": password},
        follow_redirects=False,
    )


@pytest.mark.parametrize("requested_role", ["admin", "maintenance_team"])
def test_registration_creates_citizen_with_hashed_password_and_signs_in(
    app, client, requested_role
):
    response = client.post(
        "/auth/register",
        data=registration_data(role=requested_role),
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Your citizen portal" in response.data
    with app.app_context():
        user = User.query.filter_by(email="jordan@example.com").one()
        assert user.role == "citizen"
        assert user.phone == "+1 (555) 123-4567"
        assert user.password_hash != "a-strong-citizen-password"
        assert user.check_password("a-strong-citizen-password")


def test_duplicate_registration_is_rejected_case_insensitively(app, client):
    client.post("/auth/register", data=registration_data())
    client.post("/auth/logout")

    response = client.post(
        "/auth/register",
        data=registration_data(email="JORDAN@EXAMPLE.COM"),
    )

    assert response.status_code == 409
    assert b"already exists" in response.data
    with app.app_context():
        assert User.query.count() == 1


def test_invalid_registration_fields_are_reported(client):
    response = client.post(
        "/auth/register",
        data=registration_data(
            email="not-an-email",
            phone="not a phone",
            password="short",
            confirm_password="different",
        ),
    )

    assert response.status_code == 200
    assert b"Enter a valid email address" in response.data
    assert b"valid phone number" in response.data
    assert b"at least 12 characters" in response.data
    assert b"passwords do not match" in response.data


def test_missing_registration_fields_return_validation_feedback(client):
    response = client.post("/auth/register", data={})

    assert response.status_code == 200
    assert b"This field is required" in response.data


def test_portal_selection_links_to_each_role_specific_flow(client):
    response = client.get("/auth/portals")

    assert response.status_code == 200
    assert b"Citizen login" in response.data
    assert b"/auth/citizen/login" in response.data
    assert b"/auth/citizen/register" in response.data
    assert b"Admin login" in response.data
    assert b"/auth/admin/login" in response.data
    assert b"Maintenance login" in response.data
    assert b"/auth/maintenance/login" in response.data


def test_login_rejects_wrong_password_and_accepts_correct_credentials(app, client):
    add_user(app, "citizen@example.com", "citizen")

    wrong = login(client, "citizen@example.com", "wrong-password")
    assert wrong.status_code == 200
    assert b"email address or password is incorrect" in wrong.data

    accepted = login(client, "CITIZEN@example.com")
    assert accepted.status_code == 302
    assert accepted.headers["Location"].endswith("/citizen/portal")


def test_existing_login_url_remains_a_citizen_login_alias(app, client):
    add_user(app, "citizen@example.com", "citizen")

    response = client.post(
        "/auth/login",
        data={
            "email": "citizen@example.com",
            "password": "a-strong-user-password",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/citizen/portal")


def test_logout_clears_access_to_private_portal(app, client):
    add_user(app, "citizen@example.com", "citizen")
    login(client, "citizen@example.com")

    logout_response = client.post("/auth/logout")
    private_response = client.get("/citizen/profile")

    assert logout_response.status_code == 302
    assert private_response.status_code == 302
    assert "/auth/portals" in private_response.headers["Location"]


def test_role_routes_block_other_roles_and_protect_private_profiles(app, client):
    add_user(app, "citizen@example.com", "citizen")
    add_user(app, "admin@example.com", "admin")
    add_user(app, "team@example.com", "maintenance_team")

    login(client, "citizen@example.com")
    assert client.get("/admin/portal").status_code == 403
    assert client.get("/maintenance/portal").status_code == 403
    assert client.get("/citizen/profile").status_code == 200
    assert client.get("/citizen/profile/2").status_code == 404

    client.post("/auth/logout")
    admin_login = login(client, "admin@example.com", role="admin")
    assert admin_login.headers["Location"].endswith("/admin/portal")
    assert client.get("/admin/portal").status_code == 200
    assert client.get("/citizen/profile").status_code == 403

    client.post("/auth/logout")
    maintenance_login = login(client, "team@example.com", role="maintenance_team")
    assert maintenance_login.headers["Location"].endswith("/maintenance/portal")
    assert client.get("/maintenance/portal").status_code == 302
    assert client.get("/maintenance/dashboard").status_code == 200
    assert client.get("/admin/portal").status_code == 403


def test_each_login_portal_rejects_accounts_with_another_role(app, client):
    add_user(app, "citizen@example.com", "citizen")
    add_user(app, "admin@example.com", "admin")
    add_user(app, "team@example.com", "maintenance_team")

    for path, email, expected_role in (
        ("/auth/admin/login", "citizen@example.com", "Admin"),
        ("/auth/maintenance/login", "admin@example.com", "Maintenance team"),
        ("/auth/citizen/login", "team@example.com", "Citizen"),
    ):
        response = client.post(
            path,
            data={"email": email, "password": "a-strong-user-password"},
        )
        assert response.status_code == 200
        assert f"not authorized for the {expected_role} portal".encode() in response.data
        assert client.get("/portal").status_code == 302


def test_only_admin_can_create_maintenance_accounts(app, client):
    add_user(app, "admin@example.com", "admin")
    add_user(app, "citizen@example.com", "citizen")

    login(client, "citizen@example.com")
    assert client.get("/admin/maintenance-accounts/new").status_code == 403

    client.post("/auth/logout")
    login(client, "admin@example.com", role="admin")
    form_data = registration_data(
        full_name="Morgan Technician",
        email="morgan@example.com",
        password="a-strong-maintenance-password",
        confirm_password="a-strong-maintenance-password",
        category_id="1",
    )
    response = client.post(
        "/admin/maintenance-accounts/new",
        data=form_data,
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"The maintenance account has been created." in response.data
    with app.app_context():
        maintenance_user = User.query.filter_by(email="morgan@example.com").one()
        assert maintenance_user.role == "maintenance_team"
        assert maintenance_user.check_password("a-strong-maintenance-password")


def test_citizen_can_update_only_their_own_profile(app, client):
    user_id = add_user(app, "citizen@example.com", "citizen")
    login(client, "citizen@example.com")

    response = client.post(
        "/citizen/profile",
        data={"full_name": "Jordan Updated", "phone": "555 222 4444"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Your profile has been updated" in response.data
    with app.app_context():
        user = db.session.get(User, user_id)
        assert user.full_name == "Jordan Updated"
        assert user.phone == "555 222 4444"


def test_first_admin_is_cli_only_and_only_created_once(app, client):
    public_response = client.post(
        "/auth/register",
        data=registration_data(email="public-admin@example.com", role="admin"),
    )
    assert public_response.status_code == 302

    runner = app.test_cli_runner()
    result = runner.invoke(
        args=["create-admin"],
        input=(
            "Civic Administrator\n"
            "admin@example.com\n"
            "\n"
            "a-secure-admin-password\n"
            "a-secure-admin-password\n"
        ),
    )
    assert result.exit_code == 0, result.output

    with app.app_context():
        administrator = User.query.filter_by(email="admin@example.com").one()
        assert administrator.role == "admin"
        assert administrator.check_password("a-secure-admin-password")

    duplicate = runner.invoke(args=["create-admin"])
    assert duplicate.exit_code != 0
    assert "administrator already exists" in duplicate.output.lower()


def test_authentication_forms_require_csrf_tokens(app, client):
    app.config["WTF_CSRF_ENABLED"] = True

    response = client.post(
        "/auth/login",
        data={"email": "citizen@example.com", "password": "anything"},
    )

    assert response.status_code == 400


def test_session_cookie_security_defaults_are_enabled(app):
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"


def test_auth_schema_update_preserves_existing_user_records(app):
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
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, is_active)
                VALUES
                    ('Existing Citizen', 'existing@example.com', 'existing-hash',
                     'citizen', 1)
                """
            )

        result = app.test_cli_runner().invoke(args=["upgrade-auth-schema"])

        assert result.exit_code == 0, result.output
        existing_user = db.session.get(User, 1)
        assert existing_user.full_name == "Existing Citizen"
        assert existing_user.email == "existing@example.com"
        assert existing_user.password_hash == "existing-hash"
        assert existing_user.phone is None
