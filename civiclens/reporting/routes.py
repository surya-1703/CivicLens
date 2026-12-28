import os
import secrets

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..auth import role_required
from ..extensions import db
from ..models import (
    Assignment,
    Category,
    Complaint,
    StatusHistory,
    TaskUpdate,
    TaskUpdatePhoto,
)
from ..tracking import build_complaint_timeline
from .forms import ComplaintForm
from .uploads import InvalidImageUpload, save_uploaded_image


reporting = Blueprint("reporting", __name__)


def _active_categories():
    return Category.query.filter_by(is_active=True).order_by(Category.id).all()


def _owned_complaint_or_404(complaint_id):
    return Complaint.query.filter_by(
        id=complaint_id,
        reporter_id=current_user.id,
    ).first_or_404()


def _render_report_form(form, categories, status_code=200):
    return (
        render_template(
            "reporting/new_report.html",
            form=form,
            categories=categories,
            max_image_size=current_app.config["MAX_IMAGE_SIZE"],
        ),
        status_code,
    )


def _delete_saved_image(filename):
    if filename:
        path = os.path.join(current_app.config["UPLOAD_FOLDER"], filename)
        if os.path.exists(path):
            os.remove(path)


@reporting.route("/citizen/reports/new", methods=["GET", "POST"])
@role_required("citizen")
def new_report():
    categories = _active_categories()
    form = ComplaintForm()
    form.category_id.choices = [("", "Choose an issue category")] + [
        (category.id, category.name) for category in categories
    ]

    if request.method == "GET":
        form.submission_key.data = secrets.token_urlsafe(32)

    if form.validate_on_submit():
        reporter_id = current_user.id
        existing = Complaint.query.filter_by(
            reporter_id=reporter_id,
            submission_key=form.submission_key.data,
        ).first()
        if existing:
            return redirect(
                url_for("reporting.complaint_detail", complaint_id=existing.id)
            )

        try:
            image_filename = save_uploaded_image(
                form.photo.data,
                current_app.config["UPLOAD_FOLDER"],
                current_app.config["MAX_IMAGE_SIZE"],
            )
        except InvalidImageUpload as error:
            form.photo.errors.append(str(error))
            return _render_report_form(form, categories)

        category = db.session.get(Category, form.category_id.data)
        if category is None or not category.is_active:
            _delete_saved_image(image_filename)
            form.category_id.errors.append("Choose an available category.")
            return _render_report_form(form, categories)

        complaint = Complaint(
            title=form.title.data.strip(),
            description=form.description.data.strip(),
            address=form.address.data.strip(),
            latitude=form.latitude.data,
            longitude=form.longitude.data,
            image_filename=image_filename,
            submission_key=form.submission_key.data,
            reporter_id=reporter_id,
            category=category,
        )
        status_entry = StatusHistory(
            complaint=complaint,
            previous_status=None,
            new_status="submitted",
            note="Complaint submitted by citizen.",
            is_public=True,
            changed_by_user_id=reporter_id,
        )
        db.session.add_all([complaint, status_entry])

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            _delete_saved_image(image_filename)
            existing = Complaint.query.filter_by(
                reporter_id=reporter_id,
                submission_key=form.submission_key.data,
            ).first()
            if existing:
                return redirect(
                    url_for("reporting.complaint_detail", complaint_id=existing.id)
                )
            flash("Your report could not be saved. Please review it and try again.", "error")
            return _render_report_form(form, categories, status_code=409)
        except SQLAlchemyError:
            db.session.rollback()
            _delete_saved_image(image_filename)
            raise

        flash(
            f"Your report {complaint.public_id} was submitted successfully.",
            "success",
        )
        return redirect(
            url_for("reporting.complaint_detail", complaint_id=complaint.id)
        )

    if not categories:
        abort(
            503,
            description="Report categories are not set up. Run 'flask upgrade-reporting-schema'.",
        )
    return _render_report_form(form, categories)


@reporting.get("/citizen/reports")
@role_required("citizen")
def my_reports():
    complaints = (
        Complaint.query.filter_by(reporter_id=current_user.id)
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .all()
    )
    return render_template("reporting/my_reports.html", complaints=complaints)


@reporting.get("/citizen/reports/<int:complaint_id>")
@role_required("citizen")
def complaint_detail(complaint_id):
    complaint = _owned_complaint_or_404(complaint_id)
    return render_template(
        "reporting/complaint_detail.html",
        complaint=complaint,
        timeline=build_complaint_timeline(complaint),
    )


@reporting.get("/citizen/reports/<int:complaint_id>/photo")
@role_required("citizen", "admin")
def complaint_photo(complaint_id):
    if current_user.role == "admin":
        complaint = Complaint.query.filter_by(id=complaint_id).first_or_404()
    else:
        complaint = _owned_complaint_or_404(complaint_id)
    if not complaint.image_filename:
        abort(404)

    response = send_from_directory(
        current_app.config["UPLOAD_FOLDER"],
        complaint.image_filename,
        as_attachment=False,
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@reporting.get(
    "/citizen/reports/<int:complaint_id>/updates/<int:photo_id>",
    endpoint="shared_update_photo",
)
@role_required("citizen")
def shared_update_photo(complaint_id, photo_id):
    photo = (
        TaskUpdatePhoto.query.join(TaskUpdate)
        .join(Assignment)
        .join(Complaint)
        .filter(
            TaskUpdatePhoto.id == photo_id,
            TaskUpdate.is_public.is_(True),
            Complaint.id == complaint_id,
            Complaint.reporter_id == current_user.id,
        )
        .first_or_404()
    )
    response = send_from_directory(
        current_app.config["UPLOAD_FOLDER"],
        photo.filename,
        as_attachment=False,
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
