from flask_wtf import FlaskForm
from wtforms import BooleanField, SubmitField


class NotificationPreferenceForm(FlaskForm):
    in_app_enabled = BooleanField("In-app notifications")
    email_enabled = BooleanField("Email notifications")
    notify_status_changes = BooleanField("Complaint submissions and status decisions")
    notify_assignments = BooleanField("Team assignments and acceptances")
    notify_progress = BooleanField("Work start, progress updates, and returned work")
    notify_resolution = BooleanField("Completion review and complaint resolution")
    submit = SubmitField("Save preferences")


class NotificationActionForm(FlaskForm):
    pass
