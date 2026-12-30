import os

from civiclens import create_app

app = create_app(os.environ.get("APP_ENV") or os.environ.get("FLASK_ENV") or "production")
