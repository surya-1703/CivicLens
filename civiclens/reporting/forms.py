from flask_wtf import FlaskForm
from wtforms import (
    FileField,
    FloatField,
    HiddenField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional


class ComplaintForm(FlaskForm):
    submission_key = HiddenField(validators=[DataRequired(), Length(max=64)])
    title = StringField(
        "Issue title",
        validators=[DataRequired(), Length(min=3, max=160)],
        render_kw={"maxlength": 160, "required": True, "autocomplete": "off"},
    )
    description = TextAreaField(
        "What happened?",
        validators=[DataRequired(), Length(min=10, max=5000)],
        render_kw={
            "maxlength": 5000,
            "minlength": 10,
            "required": True,
            "rows": 5,
        },
    )
    category_id = SelectField(
        "Issue category",
        coerce=lambda value: int(value) if value else None,
        validators=[DataRequired()],
        choices=[],
    )
    address = StringField(
        "Location or address",
        validators=[DataRequired(), Length(min=4, max=255)],
        render_kw={
            "maxlength": 255,
            "required": True,
            "autocomplete": "street-address",
            "placeholder": "Street, nearby landmark, or public place",
        },
    )
    latitude = FloatField(
        "Latitude",
        validators=[Optional(), NumberRange(min=-90, max=90)],
        render_kw={
            "type": "number",
            "step": "any",
            "min": -90,
            "max": 90,
            "placeholder": "Optional",
        },
    )
    longitude = FloatField(
        "Longitude",
        validators=[Optional(), NumberRange(min=-180, max=180)],
        render_kw={
            "type": "number",
            "step": "any",
            "min": -180,
            "max": 180,
            "placeholder": "Optional",
        },
    )
    photo = FileField("Photograph (optional)")
    submit = SubmitField("Submit report")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if self.latitude.data is None and self.longitude.data is None:
            return valid
        if self.latitude.data is None or self.longitude.data is None:
            self.latitude.errors.append("Enter both map coordinates, or leave both blank.")
            self.longitude.errors.append("Enter both map coordinates, or leave both blank.")
            valid = False
        return valid


class EditComplaintForm(ComplaintForm):
    submission_key = HiddenField(validators=[Optional(), Length(max=64)])
    submit = SubmitField("Save changes")


class CancelComplaintForm(FlaskForm):
    reason = TextAreaField(
        "Reason for cancellation (optional)",
        validators=[Optional(), Length(max=1000)],
        render_kw={"maxlength": 1000, "rows": 3},
    )
    submit = SubmitField("Cancel report")

