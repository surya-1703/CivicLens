import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///civiclens.db"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get(
        "SESSION_COOKIE_SECURE", "0"
    ).lower() in {"1", "true", "yes"}
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024
    MAX_IMAGE_SIZE = 5 * 1024 * 1024
    COMPLAINT_DELAY_DAYS = 14
