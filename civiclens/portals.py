from flask import Blueprint, abort, flash, redirect, render_template, url_for
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from .admin.routes import render_admin_dashboard
from .auth import role_required
from .auth.forms import MaintenanceAccountForm, ProfileForm
from .extensions import db
from .models import Category, Complaint, MaintenanceTeam, User


portals = Blueprint("portals", __name__)


@portals.get("/portal")
@role_required("citizen", "admin", "maintenance_team")
def portal():
    endpoints = {
        "citizen": "portals.citizen_portal",
        "admin": "portals.admin_portal",
        "maintenance_team": "portals.maintenance_portal",
    }
    return redirect(url_for(endpoints[current_user.role]))


@portals.get("/citizen/portal")
@role_required("citizen")
def citizen_portal():
    citizen_complaints = Complaint.query.filter_by(reporter_id=current_user.id)
    statistics = {
        "total": citizen_complaints.count(),
        "submitted": citizen_complaints.filter_by(status="submitted").count(),
        "in_progress": citizen_complaints.filter(
            Complaint.status.in_(
                ("assigned", "accepted", "in_progress", "awaiting_admin_verification")
            )
        ).count(),
        "resolved": citizen_complaints.filter(
            Complaint.status.in_(("completed", "resolved"))
        ).count(),
    }
    recent_complaints = (
        citizen_complaints.options(joinedload(Complaint.category))
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .limit(5)
        .all()
    )
    return render_template(
        "portal.html",
        heading="Your citizen portal",
        role_label="Citizen",
        message="Keep track of neighborhood issues you have reported.",
        statistics=statistics,
        recent_complaints=recent_complaints,
    )


@portals.route("/citizen/profile", methods=["GET", "POST"])
@role_required("citizen")
def citizen_profile():
    form = ProfileForm(obj=current_user)
    if form.validate_on_submit():
        current_user.full_name = form.full_name.data.strip()
        current_user.phone = form.phone.data.strip()
        db.session.commit()
        flash("Your profile has been updated.", "success")
        return redirect(url_for("portals.citizen_profile"))

    return render_template("profile.html", form=form)


@portals.get("/admin/portal")
@role_required("admin")
def admin_portal():
    return render_admin_dashboard()


@portals.route("/admin/maintenance-accounts/new", methods=["GET", "POST"])
@role_required("admin")
def create_maintenance_account():
    form = MaintenanceAccountForm()
    categories = Category.query.filter_by(is_active=True).order_by(Category.name).all()
    form.category_id.choices = [
        ("", "Choose a specialization")
    ] + [(category.id, category.name) for category in categories]
    if not categories:
        abort(
            503,
            description="Maintenance specializations are not set up. Run "
            "'flask upgrade-reporting-schema'.",
        )
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if User.query.filter(func.lower(User.email) == email).first():
            flash("An account with that email address already exists.", "error")
            return render_template("auth/maintenance_account.html", form=form), 409

        user = User(
            full_name=form.full_name.data.strip(),
            email=email,
            phone=form.phone.data.strip(),
            role="maintenance_team",
        )
        user.set_password(form.password.data)
        team = MaintenanceTeam(
            name=user.full_name,
            email=user.email,
            phone=user.phone,
            is_active=user.is_active,
            category_id=form.category_id.data,
            user=user,
        )
        db.session.add_all([user, team])
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash(
                "A maintenance account or team with those details already exists.",
                "error",
            )
            return render_template(
                "auth/maintenance_account.html",
                form=form,
                categories=categories,
            ), 409

        flash("The maintenance account has been created.", "success")
        return redirect(url_for("admin.maintenance_teams"))

    return render_template(
        "auth/maintenance_account.html",
        form=form,
        categories=categories,
    )


@portals.get("/maintenance/portal")
@role_required("maintenance_team")
def maintenance_portal():
    return redirect(url_for("maintenance.dashboard"))
