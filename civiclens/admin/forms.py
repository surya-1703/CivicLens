from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.fields.choices import SelectChoice
from wtforms.validators import (
    DataRequired,
    EqualTo,
    Length,
    Optional,
    ValidationError,
)

from ..auth.validators import PHONE_PATTERN


class ComplaintStatusForm(FlaskForm):
    status = SelectField("New status", validators=[DataRequired()], choices=[])
    share_with_citizen = BooleanField("Share this update with the citizen")
    reason = TextAreaField(
        "Update note or rejection reason",
        validators=[Optional(), Length(max=1000)],
        render_kw={"maxlength": 1000, "rows": 3},
    )
    submit = SubmitField("Save status")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if self.status.data == "rejected" and not (self.reason.data or "").strip():
            self.reason.errors.append(
                "Enter a reason before rejecting this complaint."
            )
            valid = False
        return valid


class ComplaintPriorityForm(FlaskForm):
    priority = SelectField(
        "Priority",
        choices=[
            SelectChoice("low", "Low"),
            SelectChoice("medium", "Medium"),
            SelectChoice("high", "High"),
            SelectChoice("critical", "Critical"),
        ],
        validators=[DataRequired()],
    )
    submit = SubmitField("Save priority")


class ComplaintAssignmentForm(FlaskForm):
    team_id = SelectField(
        "Maintenance team",
        coerce=lambda value: int(value) if value else None,
        validators=[DataRequired()],
        choices=[],
    )
    notes = TextAreaField(
        "Assignment notes",
        validators=[Optional(), Length(max=2000)],
        render_kw={"maxlength": 2000, "rows": 3},
    )
    submit = SubmitField("Assign complaint")


class TeamAvailabilityForm(FlaskForm):
    submit = SubmitField("Update availability")


class MaintenancePasswordResetForm(FlaskForm):
    password = PasswordField(
        "New temporary password",
        validators=[DataRequired(), Length(min=12, max=128)],
        render_kw={
            "autocomplete": "new-password",
            "minlength": 12,
            "maxlength": 128,
            "required": True,
        },
    )
    confirm_password = PasswordField(
        "Confirm password",
        validators=[
            DataRequired(),
            EqualTo("password", message="The passwords do not match."),
        ],
        render_kw={"autocomplete": "new-password", "maxlength": 128, "required": True},
    )
    submit = SubmitField("Reset password")


class CompletionReviewForm(FlaskForm):
    decision = SelectField(
        "Decision",
        choices=[
            SelectChoice("approve", "Approve as resolved"),
            SelectChoice("return", "Return for more work"),
        ],
        validators=[DataRequired()],
    )
    reason = TextAreaField(
        "Review reason",
        validators=[Optional(), Length(max=1000)],
        render_kw={"maxlength": 1000, "rows": 3},
    )
    share_with_citizen = BooleanField(
        "Share the approved completion update with the citizen"
    )
    submit = SubmitField("Save decision")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if self.decision.data == "return" and not (self.reason.data or "").strip():
            self.reason.errors.append("Enter a reason when returning a task.")
            valid = False
        return valid


class AdminProfileForm(FlaskForm):
    full_name = StringField(
        "Full name",
        validators=[DataRequired(), Length(min=2, max=120)],
        render_kw={"autocomplete": "name", "maxlength": 120, "required": True},
    )
    phone = StringField(
        "Phone number",
        validators=[Optional(), Length(max=30)],
        render_kw={"autocomplete": "tel", "maxlength": 30},
    )
    submit = SubmitField("Save profile")

    def validate_phone(self, field):
        value = (field.data or "").strip()
        if value and not PHONE_PATTERN.fullmatch(value):
            raise ValidationError("Enter a valid phone number.")


class CategoryForm(FlaskForm):
    name = StringField(
        "Category name",
        validators=[DataRequired(), Length(min=2, max=80)],
        render_kw={"maxlength": 80, "required": True},
    )
    description = TextAreaField(
        "Description (optional)",
        validators=[Optional(), Length(max=500)],
        render_kw={"maxlength": 500, "rows": 2},
    )
    submit = SubmitField("Save category")


class CategoryToggleForm(FlaskForm):
    submit = SubmitField("Update status")

