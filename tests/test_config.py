import secrets

import pytest

from civiclens import create_app
from civiclens.config import (
    Config,
    DevelopmentConfig,
    ProductionConfig,
    TestingConfig,
    get_config,
    is_weak_secret,
    normalize_database_url,
    parse_bool,
    parse_int,
    resolve_env_name,
    validate_config,
)


def _strong_key():
    return secrets.token_hex(32)


def test_default_environment_is_development(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("FLASK_ENV", raising=False)
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SECRET_KEY", _strong_key())

    cfg = get_config()

    assert issubclass(cfg, DevelopmentConfig)
    assert cfg.APP_ENV == "development"
    assert cfg.DEBUG is True
    assert cfg.TESTING is False
    assert cfg.SESSION_COOKIE_SECURE is False
    assert cfg.REMEMBER_COOKIE_SECURE is False
    assert cfg.PREFERRED_URL_SCHEME == "http"
    assert cfg.SQLALCHEMY_DATABASE_URI == "sqlite:///civiclens.db"


def test_production_environment_defaults(tmp_path):
    db_file = tmp_path / "prod.db"
    env = {
        "APP_ENV": "production",
        "SECRET_KEY": _strong_key(),
        "DATABASE_URL": f"sqlite:///{db_file.as_posix()}",
    }

    cfg = get_config(env=env)

    assert issubclass(cfg, ProductionConfig)
    assert cfg.APP_ENV == "production"
    assert cfg.DEBUG is False
    assert cfg.TESTING is False
    assert cfg.SESSION_COOKIE_SECURE is True
    assert cfg.REMEMBER_COOKIE_SECURE is True
    assert cfg.PREFERRED_URL_SCHEME == "https"


def test_testing_environment_defaults():
    env = {
        "APP_ENV": "testing",
        "SECRET_KEY": _strong_key(),
    }

    cfg = get_config(env=env)

    assert issubclass(cfg, TestingConfig)
    assert cfg.APP_ENV == "testing"
    assert cfg.DEBUG is False
    assert cfg.TESTING is True
    assert cfg.WTF_CSRF_ENABLED is False
    assert cfg.SQLALCHEMY_DATABASE_URI == "sqlite://"


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("dev", "development"),
        ("development", "development"),
        ("prod", "production"),
        ("production", "production"),
        ("test", "testing"),
        ("testing", "testing"),
    ],
)
def test_environment_aliases_and_flask_env_fallback(alias, expected):
    assert resolve_env_name(env={"APP_ENV": alias}) == expected
    assert resolve_env_name(env={"FLASK_ENV": alias}) == expected
    assert (
        resolve_env_name(env={"APP_ENV": "production", "FLASK_ENV": "development"})
        == "production"
    )


def test_unknown_environment_raises():
    with pytest.raises(RuntimeError, match="Unknown environment"):
        resolve_env_name(env={"APP_ENV": "staging-unknown"})


def test_missing_or_short_secret_key_raises():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_config({"APP_ENV": "development", "SECRET_KEY": None})

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_config({"APP_ENV": "development", "SECRET_KEY": "too-short"})


@pytest.mark.parametrize(
    "weak_value",
    [
        "a" * 40,
        "1234" * 10,
        "change-me-to-a-very-long-random-value-1234",
        "your-secret-key-here-please-replace-123456",
        "dev-secret-key-that-should-never-be-in-prod",
    ],
)
def test_production_rejects_weak_or_placeholder_secret(tmp_path, weak_value):
    assert is_weak_secret(weak_value) is True
    with pytest.raises(RuntimeError, match="too weak|placeholder"):
        validate_config(
            {
                "APP_ENV": "production",
                "DEBUG": False,
                "TESTING": False,
                "SECRET_KEY": weak_value,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'p.db').as_posix()}",
            }
        )


def test_production_refuses_debug_mode_from_env():
    env = {
        "APP_ENV": "production",
        "FLASK_DEBUG": "1",
        "SECRET_KEY": _strong_key(),
        "DATABASE_URL": "postgresql://user:pass@localhost:5432/civiclens",
    }
    with pytest.raises(RuntimeError, match="DEBUG"):
        get_config(env=env)

    env["FLASK_DEBUG"] = ""
    env["DEBUG"] = "true"
    with pytest.raises(RuntimeError, match="DEBUG"):
        get_config(env=env)


def test_production_validate_rejects_debug_testing_and_bad_db(tmp_path):
    base = {
        "APP_ENV": "production",
        "DEBUG": False,
        "TESTING": False,
        "SECRET_KEY": _strong_key(),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'p.db').as_posix()}",
    }

    with pytest.raises(RuntimeError, match="Debug mode"):
        validate_config({**base, "DEBUG": True})

    with pytest.raises(RuntimeError, match="Testing mode"):
        validate_config({**base, "TESTING": True})

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        validate_config({**base, "SQLALCHEMY_DATABASE_URI": None})

    with pytest.raises(RuntimeError, match="In-memory SQLite"):
        validate_config({**base, "SQLALCHEMY_DATABASE_URI": "sqlite://"})

    with pytest.raises(RuntimeError, match="In-memory SQLite"):
        validate_config({**base, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})


def test_database_url_normalization():
    assert (
        normalize_database_url("postgres://user:pass@host:5432/db")
        == "postgresql://user:pass@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/db")
        == "postgresql://user:pass@host:5432/db"
    )
    assert normalize_database_url("sqlite:///civiclens.db") == "sqlite:///civiclens.db"
    assert normalize_database_url("   ") is None
    assert normalize_database_url(None) is None


def test_parse_helpers_validate_values():
    assert parse_bool("true", "FLAG") is True
    assert parse_bool("1", "FLAG") is True
    assert parse_bool("yes", "FLAG") is True
    assert parse_bool("off", "FLAG") is False
    assert parse_bool("0", "FLAG") is False
    assert parse_bool(None, "FLAG", default=True) is True
    with pytest.raises(RuntimeError, match="Invalid boolean"):
        parse_bool("maybe", "FLAG")

    assert parse_int("21", "DAYS", default=14) == 21
    assert parse_int("", "DAYS", default=14) == 14
    with pytest.raises(RuntimeError, match="Invalid integer"):
        parse_int("abc", "DAYS", default=14)
    with pytest.raises(RuntimeError, match="at least 1"):
        parse_int("0", "DAYS", default=14, minimum=1)


def test_numeric_and_scheme_validation():
    base = {
        "APP_ENV": "development",
        "SECRET_KEY": _strong_key(),
    }
    with pytest.raises(RuntimeError, match="PREFERRED_URL_SCHEME"):
        validate_config({**base, "PREFERRED_URL_SCHEME": "ftp"})

    with pytest.raises(RuntimeError, match="MAX_IMAGE_SIZE cannot exceed"):
        validate_config(
            {**base, "MAX_CONTENT_LENGTH": 1000, "MAX_IMAGE_SIZE": 2000}
        )

    with pytest.raises(RuntimeError, match="COMPLAINT_DELAY_DAYS"):
        validate_config({**base, "COMPLAINT_DELAY_DAYS": 0})


def test_create_app_with_production_and_development_configs(monkeypatch, tmp_path):
    prod_db = tmp_path / "prod.db"
    upload_dir = tmp_path / "persistent-uploads"

    monkeypatch.setenv("SECRET_KEY", _strong_key())
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{prod_db.as_posix()}")
    monkeypatch.setenv("UPLOAD_FOLDER", str(upload_dir))
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)

    prod_app = create_app("production")
    assert prod_app.config["APP_ENV"] == "production"
    assert prod_app.config["DEBUG"] is False
    assert prod_app.config["TESTING"] is False
    assert prod_app.config["SESSION_COOKIE_SECURE"] is True
    assert prod_app.config["REMEMBER_COOKIE_SECURE"] is True
    assert prod_app.config["UPLOAD_FOLDER"] == str(upload_dir)
    assert upload_dir.is_dir()

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("UPLOAD_FOLDER", raising=False)
    dev_app = create_app(Config)
    assert dev_app.config["APP_ENV"] == "development"
    assert dev_app.config["DEBUG"] is True
    assert dev_app.config["SESSION_COOKIE_SECURE"] is False
    assert dev_app.config["UPLOAD_FOLDER"].endswith("uploads")


def test_create_app_rejects_raw_unconfigured_production_class():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(ProductionConfig)
