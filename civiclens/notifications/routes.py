from datetime import datetime, timezone

from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from ..auth import role_required
from ..extensions import db
from ..models import Notification
from . import notifications
from .forms import NotificationActionForm, NotificationPreferenceForm
from .service import get_or_create_preferences, unread_notification_count


@notifications.get("/notifications")
@role_required("citizen", "admin", "maintenance_team")
def list_notifications():
    unread_only = request.args.get("filter") == "unread"
    page = request.args.get("page", 1, type=int) or 1
    if page < 1:
        page = 1

    query = Notification.query.filter_by(user_id=current_user.id)
    if unread_only:
        query = query.filter_by(is_read=False)

    pagination = (
        query.order_by(Notification.created_at.desc(), Notification.id.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )
    return render_template(
        "notifications/index.html",
        notifications=pagination,
        unread_only=unread_only,
        unread_count=unread_notification_count(current_user.id),
        action_form=NotificationActionForm(),
    )


@notifications.post("/notifications/<int:notification_id>/read")
@role_required("citizen", "admin", "maintenance_team")
def mark_read(notification_id):
    form = NotificationActionForm()
    if not form.validate_on_submit():
        flash("Could not verify your request. Please try again.", "error")
        return redirect(url_for("notifications.list_notifications"))

    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=current_user.id,
    ).first_or_404()
    if not notification.is_read:
        notification.is_read = True
        notification.read_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.commit()
    return redirect(url_for("notifications.list_notifications"))


@notifications.post("/notifications/read-all")
@role_required("citizen", "admin", "maintenance_team")
def mark_all_read():
    form = NotificationActionForm()
    if not form.validate_on_submit():
        flash("Could not verify your request. Please try again.", "error")
        return redirect(url_for("notifications.list_notifications"))

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update(
        {"is_read": True, "read_at": now},
        synchronize_session=False,
    )
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications.list_notifications"))


@notifications.route("/notifications/preferences", methods=["GET", "POST"])
@role_required("citizen", "admin", "maintenance_team")
def preferences():
    prefs = get_or_create_preferences(current_user.id)
    form = NotificationPreferenceForm(obj=prefs)
    if form.validate_on_submit():
        prefs.in_app_enabled = bool(form.in_app_enabled.data)
        prefs.email_enabled = bool(form.email_enabled.data)
        prefs.notify_status_changes = bool(form.notify_status_changes.data)
        prefs.notify_assignments = bool(form.notify_assignments.data)
        prefs.notify_progress = bool(form.notify_progress.data)
        prefs.notify_resolution = bool(form.notify_resolution.data)
        db.session.commit()
        flash("Notification preferences saved.", "success")
        return redirect(url_for("notifications.preferences"))
    db.session.commit()
    return render_template("notifications/preferences.html", form=form)


@notifications.get("/api/notifications/unread-count")
@role_required("citizen", "admin", "maintenance_team")
def api_unread_count():
    response = jsonify(unread_count=unread_notification_count(current_user.id))
    response.headers["Cache-Control"] = "private, no-store"
    return response
