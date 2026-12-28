from flask_wtf import FlaskForm
from wtforms import PasswordField, SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length, ValidationError

from .validators import PHONE_PATTERN, normalize_email


class RegistrationForm(FlaskForm):
    full_name = StringField(
        "Full name",
        validators=[DataRequired(), Length(min=2, max=120)],
        render_kw={"autocomplete": "name", "maxlength": 120, "required": True},
    )
    email = StringField(
        "Email address",
        validators=[DataRequired(), Length(max=254)],
        render_kw={
            "autocomplete": "email",
            "maxlength": 254,
            "required": True,
            "type": "email",
        },
    )
    phone = StringField(
        "Phone number",
        validators=[DataRequired(), Length(max=30)],
        render_kw={
            "autocomplete": "tel",
            "maxlength": 30,
            "required": True,
            "pattern": r"\+?[0-9][0-9.\x20\x28\x29\x2d]{5,28}[0-9]",
        },
    )
    password = PasswordField(
        "Password",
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
        render_kw={
            "autocomplete": "new-password",
            "maxlength": 128,
            "required": True,
        },
    )
    submit = SubmitField("Create my citizen account")

    def validate_phone(self, field):
        if not PHONE_PATTERN.fullmatch((field.data or "").strip()):
            raise ValidationError("Enter a valid phone number.")

    def validate_email(self, field):
        normalize_form_email(field)


class MaintenanceAccountForm(RegistrationForm):
    category_id = SelectField(
        "Specialization",
        coerce=lambda value: int(value) if value else None,
        validators=[DataRequired()],
        choices=[],
    )
    submit = SubmitField("Create maintenance account")


class LoginForm(FlaskForm):
    email = StringField(
        "Email address",
        validators=[DataRequired(), Length(max=254)],
        render_kw={
            "autocomplete": "email",
            "maxlength": 254,
            "required": True,
            "type": "email",
        },
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(max=128)],
        render_kw={
            "autocomplete": "current-password",
            "maxlength": 128,
            "required": True,
        },
    )
    submit = SubmitField("Sign in")

    def validate_email(self, field):
        normalize_form_email(field)


class ProfileForm(FlaskForm):
    full_name = StringField(
        "Full name",
        validators=[DataRequired(), Length(min=2, max=120)],
        render_kw={"autocomplete": "name", "maxlength": 120, "required": True},
    )
    phone = StringField(
        "Phone number",
        validators=[DataRequired(), Length(max=30)],
        render_kw={
            "autocomplete": "tel",
            "maxlength": 30,
            "required": True,
            "pattern": r"\+?[0-9][0-9.\x20\x28\x29\x2d]{5,28}[0-9]",
        },
    )
    submit = SubmitField("Save profile")

    def validate_phone(self, field):
        if not PHONE_PATTERN.fullmatch((field.data or "").strip()):
            raise ValidationError("Enter a valid phone number.")


def normalize_form_email(field):
    normalized = normalize_email(field.data)
    if normalized is None:
        raise ValidationError("Enter a valid email address.")
    field.data = normalized
