from flask_wtf import FlaskForm
from wtforms import BooleanField, MultipleFileField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length


class TaskActionForm(FlaskForm):
    submit = SubmitField()


class TaskUpdateForm(FlaskForm):
    notes = TextAreaField(
        "Work notes",
        validators=[DataRequired(), Length(min=3, max=2000)],
        render_kw={"maxlength": 2000, "rows": 4, "required": True},
    )
    photos = MultipleFileField(
        "Progress photographs",
        render_kw={"accept": ".jpg,.jpeg,.png,.webp", "multiple": True},
    )
    share_with_citizen = BooleanField("Share these progress notes with the citizen")
    submit = SubmitField("Save update")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if len([photo for photo in (self.photos.data or []) if photo.filename]) > 3:
            self.photos.errors.append("Choose no more than 3 photographs at a time.")
            valid = False
        return valid


class TeamSelfAvailabilityForm(FlaskForm):
    submit = SubmitField("Update availability")

