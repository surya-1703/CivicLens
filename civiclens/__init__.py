import os

import click
from flask import Flask

from .config import Config
from .extensions import csrf, db, login_manager


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)
    if not app.config.get("SECRET_KEY") or len(app.config["SECRET_KEY"]) < 32:
        raise RuntimeError(
            "Set SECRET_KEY to a random value of at least 32 characters in .env."
        )
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.setdefault(
        "UPLOAD_FOLDER", os.path.join(app.instance_path, "uploads")
    )
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)

    from . import models
    from .admin import admin
    from .auth import auth
    from .commands import register_cli_commands
    from .maintenance import maintenance
    from .maps import maps
    from .portals import portals
    from .reporting.routes import reporting
    from .routes import main

    app.register_blueprint(main)
    app.register_blueprint(admin)
    app.register_blueprint(auth)
    app.register_blueprint(portals)
    app.register_blueprint(maintenance)
    app.register_blueprint(maps)
    app.register_blueprint(reporting)
    register_cli_commands(app)

    @app.cli.command("init-db")
    def init_db():
        """Create the application's database tables."""
        db.create_all()
        click.echo("Database tables created.")

    @app.errorhandler(403)
    def forbidden(_error):
        from flask import render_template

        return render_template("403.html"), 403

    @app.errorhandler(413)
    def request_too_large(_error):
        from flask import render_template

        return render_template("413.html"), 413

    return app
