from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from flask import Blueprint, current_app, flash, redirect, render_template, session, url_for
from flask_login import current_user, login_user, logout_user

from ..extensions import db
from ..logging_config import log_event
from ..models import User
from .forms import LoginForm, RegistrationForm


auth = Blueprint("auth", __name__, url_prefix="/auth")

LOGIN_PORTALS = {
    "citizen": {
        "role": "citizen",
        "label": "Citizen",
        "title": "Citizen login",
        "headline": "Your community is in focus.",
        "description": "Sign in to continue to your citizen portal.",
        "kicker": "CITIZEN PORTAL",
    },
    "admin": {
        "role": "admin",
        "label": "Admin",
        "title": "Admin login",
        "headline": "Welcome to your admin portal.",
        "description": "Sign in with your authorized administrator account.",
        "kicker": "AUTHORIZED ADMIN ACCESS",
    },
    "maintenance_team": {
        "role": "maintenance_team",
        "label": "Maintenance team",
        "title": "Maintenance team login",
        "headline": "Your team's work starts here.",
        "description": "Sign in with the account created by your CivicLens administrator.",
        "kicker": "MAINTENANCE TEAM PORTAL",
    },
}


def portal_for_role(role):
    endpoints = {
        "citizen": "portals.citizen_portal",
        "admin": "portals.admin_portal",
        "maintenance_team": "portals.maintenance_portal",
    }
    endpoint = endpoints.get(role)
    if endpoint is None:
        raise ValueError(f"Unsupported user role: {role}")
    return url_for(endpoint)


@auth.get("/portals")
def portal_selection():
    if current_user.is_authenticated:
        return redirect(portal_for_role(current_user.role))
    return render_template("auth/portal_selection.html")


@auth.route("/citizen/register", methods=["GET", "POST"], endpoint="citizen_register")
@auth.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(portal_for_role(current_user.role))

    form = RegistrationForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if User.query.filter(func.lower(User.email) == email).first():
            flash("An account with that email address already exists.", "error")
            return render_template("auth/register.html", form=form), 409

        user = User(
            full_name=form.full_name.data.strip(),
            email=email,
            phone=form.phone.data.strip(),
            role="citizen",
        )
        user.set_password(form.password.data)
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("An account with that email address already exists.", "error")
            return render_template("auth/register.html", form=form), 409

        session.clear()
        login_user(user)
        log_event(
            current_app.logger,
            20,
            "auth_register",
            "Citizen account registered.",
            user_id=user.id,
            role=user.role,
        )
        flash("Your citizen account is ready. Welcome to CivicLens.", "success")
        return redirect(portal_for_role(user.role))

    return render_template("auth/register.html", form=form)


def _login_for_role(role):
    if current_user.is_authenticated:
        if current_user.role == role:
            return redirect(portal_for_role(current_user.role))
        flash("Sign out before switching to a different portal.", "info")
        return redirect(url_for("auth.portal_selection"))

    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter(func.lower(User.email) == email).first()
        if user is None or not user.check_password(form.password.data):
            log_event(
                current_app.logger,
                30,
                "auth_login_failed",
                "Failed sign-in attempt.",
                portal=role,
            )
            flash("The email address or password is incorrect.", "error")
        elif not user.is_active:
            log_event(
                current_app.logger,
                30,
                "auth_login_inactive",
                "Inactive account sign-in attempt.",
                user_id=user.id,
                portal=role,
            )
            flash("This account is currently inactive. Please contact support.", "error")
        elif user.role != role:
            log_event(
                current_app.logger,
                30,
                "auth_login_wrong_portal",
                "Cross-portal sign-in blocked.",
                user_id=user.id,
                portal=role,
            )
            flash(
                f"This account is not authorized for the {LOGIN_PORTALS[role]['label']} portal. "
                "Choose the portal assigned to your account.",
                "error",
            )
        else:
            session.clear()
            login_user(user)
            log_event(
                current_app.logger,
                20,
                "auth_login_success",
                "User signed in.",
                user_id=user.id,
                role=user.role,
            )
            flash("You are signed in.", "success")
            return redirect(portal_for_role(user.role))

    return render_template("auth/login.html", form=form, portal=LOGIN_PORTALS[role])


@auth.route("/login", methods=["GET", "POST"])
def login():
    return _login_for_role("citizen")


@auth.route("/citizen/login", methods=["GET", "POST"], endpoint="citizen_login")
def citizen_login():
    return _login_for_role("citizen")


@auth.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    return _login_for_role("admin")


@auth.route("/maintenance/login", methods=["GET", "POST"])
def maintenance_login():
    return _login_for_role("maintenance_team")


@auth.post("/logout")
def logout():
    if current_user.is_authenticated:
        user_id = current_user.id
        role = current_user.role
        logout_user()
        session.clear()
        log_event(
            current_app.logger,
            20,
            "auth_logout",
            "User signed out.",
            user_id=user_id,
            role=role,
        )
        flash("You have been signed out.", "info")
    return redirect(url_for("main.home"))
