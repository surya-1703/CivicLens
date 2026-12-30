from email.message import EmailMessage
import smtplib
import ssl

from flask import current_app
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..logging_config import log_event
from ..models import Notification, NotificationPreference, User

EVENT_PREFERENCE_MAP = {
    "complaint_submitted": "notify_status_changes",
    "complaint_verified": "notify_status_changes",
    "complaint_rejected": "notify_status_changes",
    "complaint_under_review": "notify_status_changes",
    "complaint_cancelled": "notify_status_changes",
    "complaint_edited": "notify_status_changes",
    "team_assigned": "notify_assignments",
    "work_accepted": "notify_assignments",
    "work_started": "notify_progress",
    "progress_updated": "notify_progress",
    "completion_submitted": "notify_resolution",
    "completion_approved": "notify_resolution",
    "completion_returned": "notify_progress",
    "complaint_resolved": "notify_resolution",
}


def get_or_create_preferences(user_id):
    prefs = NotificationPreference.query.filter_by(user_id=user_id).first()
    if prefs is None:
        prefs = NotificationPreference(user_id=user_id)
        db.session.add(prefs)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            prefs = NotificationPreference.query.filter_by(user_id=user_id).first()
    return prefs


def _event_enabled(prefs, event_type):
    if prefs is None:
        return True
    field_name = EVENT_PREFERENCE_MAP.get(event_type)
    if field_name and not getattr(prefs, field_name, True):
        return False
    return True


def send_email_notification(recipient_email, subject, body):
    """Send an email notification if SMTP is configured; never raise on delivery failure."""
    config = current_app.config
    if not config.get("MAIL_ENABLED"):
        return False
    host = config.get("MAIL_HOST")
    sender = config.get("MAIL_FROM")
    if not host or not sender or not recipient_email:
        return False

    message = EmailMessage()
    message["Subject"] = subject[:160]
    message["From"] = sender
    message["To"] = recipient_email
    message.set_content(body)

    port = int(config.get("MAIL_PORT", 587))
    timeout = int(config.get("MAIL_TIMEOUT", 10))
    username = config.get("MAIL_USERNAME")
    password = config.get("MAIL_PASSWORD")
    use_ssl = bool(config.get("MAIL_USE_SSL", False))
    use_tls = bool(config.get("MAIL_USE_TLS", True))

    try:
        if use_ssl:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as smtp:
                if username and password:
                    smtp.login(username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as smtp:
                if use_tls:
                    context = ssl.create_default_context()
                    smtp.starttls(context=context)
                if username and password:
                    smtp.login(username, password)
                smtp.send_message(message)
        log_event(
            current_app.logger,
            20,
            "email_sent",
            "Notification email dispatched.",
            subject=subject[:80],
        )
        return True
    except Exception as exc:
        log_event(
            current_app.logger,
            40,
            "email_failed",
            "Failed to dispatch notification email.",
            error_type=type(exc).__name__,
        )
        return False


def notify_user(
    user,
    event_type,
    title,
    message,
    complaint=None,
    link_url=None,
    dedupe_key=None,
    commit=False,
    send_email=True,
):
    """Create a privacy-safe in-app notification and optionally email the user.

    Callers should pass only non-sensitive summaries appropriate for the recipient's role.
    """
    if user is None or not user.is_active:
        return None

    prefs = get_or_create_preferences(user.id)
    if not _event_enabled(prefs, event_type):
        return None

    if dedupe_key and Notification.query.filter_by(dedupe_key=dedupe_key).first():
        return None

    notification = None
    if prefs.in_app_enabled:
        notification = Notification(
            user_id=user.id,
            complaint_id=complaint.id if complaint is not None else None,
            event_type=event_type,
            title=title[:160],
            message=message,
            link_url=link_url,
            dedupe_key=dedupe_key,
        )
        db.session.add(notification)
        try:
            if commit:
                db.session.commit()
            else:
                db.session.flush()
        except IntegrityError:
            db.session.rollback()
            return None

    if send_email and prefs.email_enabled:
        email_body = (
            f"Hello {user.full_name},\n\n"
            f"{message}\n\n"
            "Sign in to CivicLens to view full details.\n"
            "Please do not reply to this automated message.\n"
        )
        send_email_notification(
            recipient_email=user.email,
            subject=f"CivicLens: {title}",
            body=email_body,
        )

    return notification


def notify_active_admins(event_type, title, message, complaint=None, link_url=None, dedupe_prefix=None):
    admins = User.query.filter_by(role="admin", is_active=True).all()
    for admin_user in admins:
        dedupe_key = f"{dedupe_prefix}:user:{admin_user.id}" if dedupe_prefix else None
        notify_user(
            admin_user,
            event_type=event_type,
            title=title,
            message=message,
            complaint=complaint,
            link_url=link_url,
            dedupe_key=dedupe_key,
            commit=False,
        )


def unread_notification_count(user_id):
    return Notification.query.filter_by(user_id=user_id, is_read=False).count()
