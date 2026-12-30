import os
import re
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()

_TRUTHY_VALUES = {"1", "true", "yes", "on"}
_FALSY_VALUES = {"0", "false", "no", "off"}
_PLACEHOLDER_PATTERNS = (
    "change-me",
    "changeme",
    "your-secret",
    "replace-with",
    "dev-secret",
    "development-secret",
    "test-secret",
    "example-secret",
    "placeholder",
    "default-secret",
)


def parse_bool(value, name, default=False):
    if value is None or str(value).strip() == "":
        return default
    normalized = str(value).strip().lower()
    if normalized in _TRUTHY_VALUES:
        return True
    if normalized in _FALSY_VALUES:
        return False
    raise RuntimeError(
        f"Invalid boolean value for {name}: {value!r}. "
        "Use one of: 1, 0, true, false, yes, no, on, off."
    )


def parse_int(value, name, default, minimum=1):
    if value is None or str(value).strip() == "":
        return default
    try:
        parsed = int(str(value).strip())
    except ValueError as exc:
        raise RuntimeError(
            f"Invalid integer value for {name}: {value!r}."
        ) from exc
    if minimum is not None and parsed < minimum:
        raise RuntimeError(f"{name} must be at least {minimum}.")
    return parsed


def normalize_database_url(url):
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if cleaned.startswith("postgres://"):
        return "postgresql://" + cleaned[len("postgres://") :]
    return cleaned


def is_weak_secret(secret):
    if not secret:
        return True
    stripped = secret.strip()
    if len(stripped) < 32:
        return True
    lowered = stripped.lower()
    if any(pattern in lowered for pattern in _PLACEHOLDER_PATTERNS):
        return True
    if len(set(stripped)) < 8:
        return True
    if re.fullmatch(r"(.)\1+", stripped):
        return True
    return False


def _is_in_memory_sqlite(uri):
    normalized = (uri or "").strip().lower()
    return normalized in {"sqlite://", "sqlite:///:memory:", "sqlite:///:memory"}


class Config:
    APP_ENV = "base"
    DEBUG = False
    TESTING = False
    SECRET_KEY = None
    SQLALCHEMY_DATABASE_URI = None
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    SESSION_COOKIE_NAME = "civiclens_session"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = False
    REMEMBER_COOKIE_NAME = "civiclens_remember"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    WTF_CSRF_TIME_LIMIT = 3600
    PREFERRED_URL_SCHEME = "http"
    TRUST_PROXY_COUNT = 0
    LOG_LEVEL = "INFO"
    LOG_FORMAT = ""
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024
    MAX_IMAGE_SIZE = 5 * 1024 * 1024
    COMPLAINT_DELAY_DAYS = 14
    UPLOAD_FOLDER = None
    MAIL_ENABLED = False
    MAIL_HOST = None
    MAIL_PORT = 587
    MAIL_USERNAME = None
    MAIL_PASSWORD = None
    MAIL_USE_TLS = True
    MAIL_USE_SSL = False
    MAIL_FROM = None
    MAIL_TIMEOUT = 10


class DevelopmentConfig(Config):
    APP_ENV = "development"
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///civiclens.db"
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    PREFERRED_URL_SCHEME = "http"


class TestingConfig(Config):
    APP_ENV = "testing"
    DEBUG = False
    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    PREFERRED_URL_SCHEME = "http"


class ProductionConfig(Config):
    APP_ENV = "production"
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "dev": DevelopmentConfig,
    "testing": TestingConfig,
    "test": TestingConfig,
    "production": ProductionConfig,
    "prod": ProductionConfig,
}


def resolve_env_name(env_name=None, env=None):
    source = os.environ if env is None else env
    raw = env_name if env_name is not None else (
        source.get("APP_ENV") or source.get("FLASK_ENV") or "development"
    )
    normalized = str(raw).strip().lower()
    if normalized not in CONFIG_MAP:
        valid = ", ".join(sorted({"development", "testing", "production"}))
        raise RuntimeError(
            f"Unknown environment {raw!r}. Expected one of: {valid}."
        )
    return CONFIG_MAP[normalized].APP_ENV


def get_config(env_name=None, env=None):
    source = os.environ if env is None else env
    resolved = resolve_env_name(env_name=env_name, env=source)
    base_cls = CONFIG_MAP[resolved]

    debug_raw = source.get("FLASK_DEBUG")
    if debug_raw is None or str(debug_raw).strip() == "":
        debug_raw = source.get("DEBUG")

    if resolved == "production":
        if debug_raw is not None and str(debug_raw).strip() != "":
            if parse_bool(debug_raw, "FLASK_DEBUG", default=False):
                raise RuntimeError(
                    "DEBUG / FLASK_DEBUG must not be enabled in production."
                )
        debug_value = False
    elif resolved == "testing":
        debug_value = parse_bool(debug_raw, "FLASK_DEBUG", default=False)
    else:
        debug_value = parse_bool(debug_raw, "FLASK_DEBUG", default=base_cls.DEBUG)

    secret_key = source.get("SECRET_KEY")
    database_url = normalize_database_url(source.get("DATABASE_URL"))
    if database_url is None:
        database_url = base_cls.SQLALCHEMY_DATABASE_URI

    session_cookie_secure = parse_bool(
        source.get("SESSION_COOKIE_SECURE"),
        "SESSION_COOKIE_SECURE",
        default=base_cls.SESSION_COOKIE_SECURE,
    )
    remember_cookie_secure = parse_bool(
        source.get("REMEMBER_COOKIE_SECURE"),
        "REMEMBER_COOKIE_SECURE",
        default=session_cookie_secure if resolved == "production" else base_cls.REMEMBER_COOKIE_SECURE,
    )
    preferred_url_scheme = (
        (source.get("PREFERRED_URL_SCHEME") or base_cls.PREFERRED_URL_SCHEME)
        .strip()
        .lower()
    )
    upload_folder = (source.get("UPLOAD_FOLDER") or "").strip() or None
    max_content_length = parse_int(
        source.get("MAX_CONTENT_LENGTH"),
        "MAX_CONTENT_LENGTH",
        default=base_cls.MAX_CONTENT_LENGTH,
        minimum=1,
    )
    max_image_size = parse_int(
        source.get("MAX_IMAGE_SIZE"),
        "MAX_IMAGE_SIZE",
        default=base_cls.MAX_IMAGE_SIZE,
        minimum=1,
    )
    complaint_delay_days = parse_int(
        source.get("COMPLAINT_DELAY_DAYS"),
        "COMPLAINT_DELAY_DAYS",
        default=base_cls.COMPLAINT_DELAY_DAYS,
        minimum=1,
    )
    trust_proxy_count = parse_int(
        source.get("TRUST_PROXY_COUNT"),
        "TRUST_PROXY_COUNT",
        default=1 if resolved == "production" else base_cls.TRUST_PROXY_COUNT,
        minimum=0,
    )
    wtf_csrf_time_limit = parse_int(
        source.get("WTF_CSRF_TIME_LIMIT"),
        "WTF_CSRF_TIME_LIMIT",
        default=base_cls.WTF_CSRF_TIME_LIMIT,
        minimum=60,
    )
    log_level = (source.get("LOG_LEVEL") or base_cls.LOG_LEVEL).strip().upper()
    log_format = (source.get("LOG_FORMAT") or base_cls.LOG_FORMAT).strip().lower()

    mail_enabled = parse_bool(
        source.get("MAIL_ENABLED"), "MAIL_ENABLED", default=base_cls.MAIL_ENABLED
    )
    mail_host = (source.get("MAIL_HOST") or "").strip() or None
    mail_port = parse_int(
        source.get("MAIL_PORT"), "MAIL_PORT", default=base_cls.MAIL_PORT, minimum=1
    )
    mail_username = (source.get("MAIL_USERNAME") or "").strip() or None
    mail_password = source.get("MAIL_PASSWORD") or None
    mail_use_tls = parse_bool(
        source.get("MAIL_USE_TLS"), "MAIL_USE_TLS", default=base_cls.MAIL_USE_TLS
    )
    mail_use_ssl = parse_bool(
        source.get("MAIL_USE_SSL"), "MAIL_USE_SSL", default=base_cls.MAIL_USE_SSL
    )
    mail_from = (source.get("MAIL_FROM") or "").strip() or None
    mail_timeout = parse_int(
        source.get("MAIL_TIMEOUT"),
        "MAIL_TIMEOUT",
        default=base_cls.MAIL_TIMEOUT,
        minimum=1,
    )

    attrs = {
        "APP_ENV": resolved,
        "DEBUG": debug_value,
        "SECRET_KEY": secret_key,
        "SQLALCHEMY_DATABASE_URI": database_url,
        "SESSION_COOKIE_SECURE": session_cookie_secure,
        "REMEMBER_COOKIE_SECURE": remember_cookie_secure,
        "PREFERRED_URL_SCHEME": preferred_url_scheme,
        "TRUST_PROXY_COUNT": trust_proxy_count,
        "WTF_CSRF_TIME_LIMIT": wtf_csrf_time_limit,
        "LOG_LEVEL": log_level,
        "LOG_FORMAT": log_format,
        "UPLOAD_FOLDER": upload_folder,
        "MAX_CONTENT_LENGTH": max_content_length,
        "MAX_IMAGE_SIZE": max_image_size,
        "COMPLAINT_DELAY_DAYS": complaint_delay_days,
        "MAIL_ENABLED": mail_enabled,
        "MAIL_HOST": mail_host,
        "MAIL_PORT": mail_port,
        "MAIL_USERNAME": mail_username,
        "MAIL_PASSWORD": mail_password,
        "MAIL_USE_TLS": mail_use_tls,
        "MAIL_USE_SSL": mail_use_ssl,
        "MAIL_FROM": mail_from,
        "MAIL_TIMEOUT": mail_timeout,
    }
    return type(f"Resolved{base_cls.__name__}", (base_cls,), attrs)


def validate_config(config):
    app_env = str(config.get("APP_ENV") or "development").strip().lower()
    is_production = app_env == "production"

    secret_key = config.get("SECRET_KEY")
    if not isinstance(secret_key, str) or len(secret_key.strip()) < 32:
        raise RuntimeError(
            "Set SECRET_KEY to a random value of at least 32 characters in the environment or .env."
        )

    if is_production:
        if config.get("DEBUG"):
            raise RuntimeError("Debug mode must be disabled in production.")
        if config.get("TESTING"):
            raise RuntimeError("Testing mode must be disabled in production.")
        if is_weak_secret(secret_key):
            raise RuntimeError(
                "SECRET_KEY is too weak or uses a placeholder value for production. "
                "Generate a strong random key (for example: python -c \"import secrets; print(secrets.token_hex(32))\")."
            )
        database_url = config.get("SQLALCHEMY_DATABASE_URI")
        if not isinstance(database_url, str) or not database_url.strip():
            raise RuntimeError(
                "DATABASE_URL must be configured when running in production."
            )
        if _is_in_memory_sqlite(database_url):
            raise RuntimeError(
                "In-memory SQLite databases are not allowed in production."
            )

    preferred_scheme = config.get("PREFERRED_URL_SCHEME")
    if preferred_scheme is not None and preferred_scheme not in {"http", "https"}:
        raise RuntimeError(
            f"PREFERRED_URL_SCHEME must be 'http' or 'https', got {preferred_scheme!r}."
        )

    log_format = config.get("LOG_FORMAT")
    if log_format not in (None, "", "text", "json"):
        raise RuntimeError(
            f"LOG_FORMAT must be 'text' or 'json', got {log_format!r}."
        )

    max_content_length = config.get("MAX_CONTENT_LENGTH")
    if max_content_length is not None and max_content_length <= 0:
        raise RuntimeError("MAX_CONTENT_LENGTH must be a positive integer.")

    max_image_size = config.get("MAX_IMAGE_SIZE")
    if max_image_size is not None and max_image_size <= 0:
        raise RuntimeError("MAX_IMAGE_SIZE must be a positive integer.")

    if (
        max_content_length is not None
        and max_image_size is not None
        and max_image_size > max_content_length
    ):
        raise RuntimeError("MAX_IMAGE_SIZE cannot exceed MAX_CONTENT_LENGTH.")

    delay_days = config.get("COMPLAINT_DELAY_DAYS")
    if delay_days is not None and delay_days < 1:
        raise RuntimeError("COMPLAINT_DELAY_DAYS must be at least 1.")

    if config.get("MAIL_ENABLED") and not (
        config.get("MAIL_HOST") and config.get("MAIL_FROM")
    ):
        raise RuntimeError(
            "MAIL_HOST and MAIL_FROM must be configured when MAIL_ENABLED is true."
        )


