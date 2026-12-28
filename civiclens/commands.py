import re

import click
from sqlalchemy import inspect

from .auth.validators import PHONE_PATTERN, normalize_email
from .extensions import db
from .models import COMPLAINT_STATUSES, User
from .reporting.categories import seed_default_categories


def register_cli_commands(app):
    @app.cli.command("upgrade-auth-schema")
    def upgrade_auth_schema():
        """Apply the additive user schema update required by authentication."""
        inspector = inspect(db.engine)
        if "users" not in inspector.get_table_names():
            raise click.ClickException(
                "The users table does not exist. Run 'flask init-db' first."
            )

        columns = {column["name"] for column in inspector.get_columns("users")}
        if "phone" not in columns:
            with db.engine.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE users ADD COLUMN phone VARCHAR(30)"
                )
            click.echo("Added the nullable phone column to users.")
        else:
            click.echo("Authentication schema is already up to date.")

    @app.cli.command("create-admin")
    def create_admin():
        """Create the first administrator account from secure prompts."""
        inspector = inspect(db.engine)
        if "users" not in inspector.get_table_names():
            raise click.ClickException(
                "The users table does not exist. Run 'flask init-db' first."
            )
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "phone" not in columns:
            raise click.ClickException(
                "Run 'flask upgrade-auth-schema' before creating an administrator."
            )
        if User.query.filter_by(role="admin").first():
            raise click.ClickException(
                "An administrator already exists. Public admin creation is disabled."
            )

        full_name = click.prompt("Administrator full name").strip()
        if len(full_name) < 2 or len(full_name) > 120:
            raise click.ClickException("Name must be between 2 and 120 characters.")

        raw_email = click.prompt("Administrator email").strip()
        email = normalize_email(raw_email)
        if email is None:
            raise click.ClickException("Enter a valid email address.")
        if User.query.filter(db.func.lower(User.email) == email).first():
            raise click.ClickException("An account with that email already exists.")

        phone = click.prompt("Phone number (optional)", default="", show_default=False)
        phone = phone.strip()
        if phone and not PHONE_PATTERN.fullmatch(phone):
            raise click.ClickException("Enter a valid phone number.")
        password = click.prompt(
            "Administrator password (minimum 12 characters)",
            hide_input=True,
            confirmation_prompt=True,
        )
        if len(password) < 12 or len(password) > 128:
            raise click.ClickException("Password must be between 12 and 128 characters.")

        user = User(
            full_name=full_name,
            email=email,
            phone=phone or None,
            role="admin",
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Administrator account created for {email}.")

    @app.cli.command("upgrade-reporting-schema")
    def upgrade_reporting_schema():
        """Add reporting fields safely and install the standard categories."""
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        if "complaints" not in tables or "categories" not in tables:
            raise click.ClickException(
                "Reporting tables are missing. Run 'flask init-db' first."
            )

        complaint_columns = {
            column["name"] for column in inspector.get_columns("complaints")
        }
        with db.engine.begin() as connection:
            if "image_filename" not in complaint_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE complaints ADD COLUMN image_filename VARCHAR(80)"
                )
            if "submission_key" not in complaint_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE complaints ADD COLUMN submission_key VARCHAR(64)"
                )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_complaints_submission_key ON complaints (submission_key)"
            )

        seed_default_categories()
        click.echo("Reporting schema and standard categories are ready.")

    @app.cli.command("upgrade-admin-schema")
    def upgrade_admin_schema():
        """Add complaint workflow fields and safely expand SQLite status checks."""
        if db.engine.dialect.name != "sqlite":
            raise click.ClickException(
                "The admin schema upgrade currently supports SQLite databases."
            )

        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        required = {"users", "complaints", "status_history", "maintenance_teams"}
        if not required.issubset(tables):
            missing = ", ".join(sorted(required - tables))
            raise click.ClickException(
                f"Required tables are missing ({missing}). Run 'flask init-db' first."
            )

        raw_connection = db.engine.raw_connection()
        cursor = raw_connection.cursor()
        foreign_keys_enabled = bool(
            cursor.execute("PRAGMA foreign_keys").fetchone()[0]
        )
        if foreign_keys_enabled:
            cursor.execute("PRAGMA foreign_keys=OFF")

        try:
            cursor.execute("BEGIN IMMEDIATE")
            complaint_columns = {
                row[1] for row in cursor.execute("PRAGMA table_info(complaints)")
            }
            if "priority" not in complaint_columns:
                cursor.execute(
                    "ALTER TABLE complaints ADD COLUMN priority VARCHAR(16) "
                    "NOT NULL DEFAULT 'medium' "
                    "CHECK (priority IN ('low', 'medium', 'high', 'critical'))"
                )

            _expand_status_checks(cursor, "complaints")
            _expand_status_checks(cursor, "status_history")

            team_columns = {
                row[1] for row in cursor.execute("PRAGMA table_info(maintenance_teams)")
            }
            if "user_id" not in team_columns:
                cursor.execute(
                    "ALTER TABLE maintenance_teams ADD COLUMN "
                    "user_id INTEGER REFERENCES users(id)"
                )
            cursor.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_maintenance_teams_user_id ON maintenance_teams (user_id)"
            )
            _link_existing_maintenance_accounts(cursor)

            violations = cursor.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise click.ClickException(
                    "The admin schema update found existing foreign-key violations; "
                    "no changes were saved."
                )
            raw_connection.commit()
        except Exception:
            raw_connection.rollback()
            raise
        finally:
            if foreign_keys_enabled:
                cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
            raw_connection.close()

        db.session.expire_all()
        click.echo(
            "Admin workflow schema is ready. Existing reports and maintenance "
            "accounts were preserved."
        )

    @app.cli.command("upgrade-maintenance-schema")
    def upgrade_maintenance_schema():
        """Add maintenance specialization and task-update storage safely."""
        if db.engine.dialect.name != "sqlite":
            raise click.ClickException(
                "The maintenance schema upgrade currently supports SQLite databases."
            )

        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        required = {
            "assignments",
            "categories",
            "complaints",
            "maintenance_teams",
            "status_history",
            "users",
        }
        if not required.issubset(tables):
            missing = ", ".join(sorted(required - tables))
            raise click.ClickException(
                f"Required tables are missing ({missing}). Run the earlier "
                "database upgrades first."
            )

        raw_connection = db.engine.raw_connection()
        cursor = raw_connection.cursor()
        foreign_keys_enabled = bool(
            cursor.execute("PRAGMA foreign_keys").fetchone()[0]
        )
        if foreign_keys_enabled:
            cursor.execute("PRAGMA foreign_keys=OFF")

        try:
            cursor.execute("BEGIN IMMEDIATE")
            _expand_status_checks(cursor, "complaints")
            _expand_status_checks(cursor, "status_history")

            team_columns = {
                row[1]
                for row in cursor.execute("PRAGMA table_info(maintenance_teams)")
            }
            if "category_id" not in team_columns:
                cursor.execute(
                    "ALTER TABLE maintenance_teams ADD COLUMN "
                    "category_id INTEGER REFERENCES categories(id)"
                )

            history_columns = {
                row[1]
                for row in cursor.execute("PRAGMA table_info(status_history)")
            }
            if "is_public" not in history_columns:
                cursor.execute(
                    "ALTER TABLE status_history ADD COLUMN "
                    "is_public BOOLEAN NOT NULL DEFAULT 0"
                )

            if "task_updates" in tables:
                update_columns = {
                    row[1]
                    for row in cursor.execute("PRAGMA table_info(task_updates)")
                }
                if "is_public" not in update_columns:
                    cursor.execute(
                        "ALTER TABLE task_updates ADD COLUMN "
                        "is_public BOOLEAN NOT NULL DEFAULT 0"
                    )

            violations = cursor.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise click.ClickException(
                    "The maintenance schema update found existing foreign-key "
                    "violations; no changes were saved."
                )
            raw_connection.commit()
        except Exception:
            raw_connection.rollback()
            raise
        finally:
            if foreign_keys_enabled:
                cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
            raw_connection.close()

        db.session.expire_all()
        db.create_all()
        with db.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_complaints_coordinates "
                "ON complaints (latitude, longitude)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_complaints_map_filters "
                "ON complaints (category_id, status, priority, created_at)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS "
                "ix_status_history_complaint_created "
                "ON status_history (complaint_id, created_at)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_task_updates_public "
                "ON task_updates (is_public, created_at)"
            )
        click.echo(
            "Maintenance task schema is ready. Existing accounts, complaints, "
            "assignments, and status history were preserved."
        )


def _expand_status_checks(cursor, table_name):
    table_sql_row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    if table_sql_row is None:
        raise click.ClickException(f"The {table_name} table is missing.")

    table_sql = table_sql_row[0]
    statuses = COMPLAINT_STATUSES
    if all(f"'{status}'" in table_sql for status in statuses):
        return

    status_values = ", ".join(f"'{status}'" for status in statuses)
    pattern = re.compile(
        r"((?:status|previous_status|new_status)\s+IN\s*\()[^)]*(\))",
        flags=re.IGNORECASE,
    )
    updated_sql, replacements = pattern.subn(
        lambda match: f"{match.group(1)}{status_values}{match.group(2)}",
        table_sql,
    )
    expected_replacements = 2 if table_name == "status_history" else 1
    if replacements < expected_replacements:
        raise click.ClickException(
            f"Could not safely expand the status constraint in {table_name}."
        )

    temporary_table = f"{table_name}_admin_upgrade"
    existing_temporary_table = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (temporary_table,),
    ).fetchone()
    if existing_temporary_table:
        raise click.ClickException(
            f"Temporary table {temporary_table} already exists; inspect the database "
            "before retrying the upgrade."
        )

    create_table_pattern = re.compile(
        rf"(?i)^(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)"
        rf'(?:"{re.escape(table_name)}"|`{re.escape(table_name)}`|'
        rf"\[{re.escape(table_name)}\]|{re.escape(table_name)})(?=\s|\()"
    )
    updated_sql, table_replacements = create_table_pattern.subn(
        rf"\g<1>{temporary_table}",
        updated_sql,
        count=1,
    )
    if table_replacements != 1:
        raise click.ClickException(
            f"Could not safely prepare the {table_name} table upgrade."
        )
    if updated_sql == table_sql:
        raise click.ClickException(
            f"Could not safely prepare the {table_name} table upgrade."
        )

    indexes = [
        row[0]
        for row in cursor.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (table_name,),
        )
    ]
    triggers = [
        row[0]
        for row in cursor.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='trigger' AND tbl_name=? AND sql IS NOT NULL",
            (table_name,),
        )
    ]
    columns = [
        row[1] for row in cursor.execute(f"PRAGMA table_info({table_name})")
    ]
    quoted_columns = ", ".join(f'"{column}"' for column in columns)

    cursor.execute(updated_sql)
    cursor.execute(
        f"INSERT INTO {temporary_table} ({quoted_columns}) "
        f"SELECT {quoted_columns} FROM {table_name}"
    )
    cursor.execute(f"DROP TABLE {table_name}")
    cursor.execute(f"ALTER TABLE {temporary_table} RENAME TO {table_name}")
    for index_sql in indexes:
        cursor.execute(index_sql)
    for trigger_sql in triggers:
        cursor.execute(trigger_sql)


def _link_existing_maintenance_accounts(cursor):
    accounts = cursor.execute(
        "SELECT id, full_name, email, phone, is_active FROM users "
        "WHERE role='maintenance_team' ORDER BY id"
    ).fetchall()
    for user_id, name, email, phone, is_active in accounts:
        linked = cursor.execute(
            "SELECT id FROM maintenance_teams WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if linked:
            continue

        existing_email = cursor.execute(
            "SELECT id, user_id FROM maintenance_teams "
            "WHERE lower(email)=lower(?)",
            (email,),
        ).fetchone()
        if existing_email:
            team_id, linked_user_id = existing_email
            if linked_user_id not in (None, user_id):
                raise click.ClickException(
                    "A maintenance team email is already linked to another account. "
                    "Resolve the duplicate before retrying the schema update."
                )
            cursor.execute(
                "UPDATE maintenance_teams SET user_id=?, is_active=? WHERE id=?",
                (user_id, is_active, team_id),
            )
            continue

        name_conflict = cursor.execute(
            "SELECT 1 FROM maintenance_teams WHERE lower(name)=lower(?)",
            (name,),
        ).fetchone()
        if name_conflict:
            raise click.ClickException(
                "A maintenance team has the same name as an existing account. "
                "Resolve the duplicate before retrying the schema update."
            )
        cursor.execute(
            "INSERT INTO maintenance_teams "
            "(name, email, phone, is_active, user_id) VALUES (?, ?, ?, ?, ?)",
            (name, email, phone, is_active, user_id),
        )
