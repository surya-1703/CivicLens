import secrets

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload

from ..auth import role_required
from ..extensions import db
from ..models import (
    COMPLAINT_STATUSES,
    Assignment,
    Category,
    Complaint,
    StatusHistory,
    TaskUpdate,
    TaskUpdatePhoto,
)
from ..notifications.service import notify_active_admins, notify_user
from ..tracking import build_complaint_timeline
from .forms import CancelComplaintForm, ComplaintForm, EditComplaintForm
from .uploads import (
    InvalidImageUpload,
    delete_uploaded_image,
    save_uploaded_image,
    send_private_image,
)


reporting = Blueprint("reporting", __name__)
EDITABLE_STATUSES = ("submitted", "under_review")


def _active_categories():
    return Category.query.filter_by(is_active=True).order_by(Category.id).all()


def _owned_complaint_or_404(complaint_id):
    return Complaint.query.filter_by(
        id=complaint_id,
        reporter_id=current_user.id,
    ).first_or_404()


def _render_report_form(form, categories, status_code=200, template="reporting/new_report.html", complaint=None):
    return (
        render_template(
            template,
            form=form,
            categories=categories,
            complaint=complaint,
            max_image_size=current_app.config["MAX_IMAGE_SIZE"],
        ),
        status_code,
    )


def _delete_saved_image(filename):
    delete_uploaded_image(current_app.config["UPLOAD_FOLDER"], filename)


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
            db.session.flush()
            notify_user(
                current_user,
                event_type="complaint_submitted",
                title=f"Report {complaint.public_id} submitted",
                message=f"Your complaint {complaint.public_id} has been received and queued for review.",
                complaint=complaint,
                link_url=url_for("reporting.complaint_detail", complaint_id=complaint.id),
                dedupe_key=f"complaint_submitted:{complaint.id}:user:{current_user.id}",
            )
            notify_active_admins(
                event_type="complaint_submitted",
                title=f"New report {complaint.public_id}",
                message=f"A new report ({complaint.public_id}) in {category.name} is awaiting review.",
                complaint=complaint,
                link_url=url_for("admin.complaint_detail", complaint_id=complaint.id),
                dedupe_prefix=f"complaint_submitted_admin:{complaint.id}",
            )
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
    status_filter = request.args.get("status", "").strip()
    category_filter = request.args.get("category", "").strip()
    search = request.args.get("q", "").strip()
    sort = request.args.get("sort", "newest").strip()
    page = request.args.get("page", 1, type=int) or 1
    if page < 1:
        page = 1

    query = Complaint.query.options(joinedload(Complaint.category)).filter_by(
        reporter_id=current_user.id
    )
    if status_filter and status_filter in COMPLAINT_STATUSES:
        query = query.filter(Complaint.status == status_filter)
    else:
        status_filter = ""

    category_id = None
    if category_filter and category_filter.isdecimal():
        category_id = int(category_filter)
        query = query.filter(Complaint.category_id == category_id)
    else:
        category_filter = ""

    if search:
        filters = [
            Complaint.title.contains(search, autoescape=True),
            Complaint.address.contains(search, autoescape=True),
            Complaint.description.contains(search, autoescape=True),
        ]
        normalized_id = search.upper().removeprefix("CL-")
        if normalized_id.isdecimal():
            filters.append(Complaint.id == int(normalized_id))
        query = query.filter(or_(*filters))

    if sort == "oldest":
        query = query.order_by(Complaint.created_at.asc(), Complaint.id.asc())
    elif sort == "updated":
        query = query.order_by(Complaint.updated_at.desc(), Complaint.id.desc())
    else:
        sort = "newest"
        query = query.order_by(Complaint.created_at.desc(), Complaint.id.desc())

    pagination = query.paginate(page=page, per_page=15, error_out=False)
    categories = Category.query.order_by(Category.name).all()
    return render_template(
        "reporting/my_reports.html",
        complaints=pagination.items,
        pagination=pagination,
        categories=categories,
        statuses=COMPLAINT_STATUSES,
        status_filter=status_filter,
        category_filter=category_filter,
        search=search,
        sort=sort,
    )


@reporting.get("/citizen/reports/<int:complaint_id>")
@role_required("citizen")
def complaint_detail(complaint_id):
    complaint = _owned_complaint_or_404(complaint_id)
    can_modify = complaint.status in EDITABLE_STATUSES
    return render_template(
        "reporting/complaint_detail.html",
        complaint=complaint,
        timeline=build_complaint_timeline(complaint),
        can_modify=can_modify,
        cancel_form=CancelComplaintForm() if can_modify else None,
    )


@reporting.route("/citizen/reports/<int:complaint_id>/edit", methods=["GET", "POST"])
@role_required("citizen")
def edit_report(complaint_id):
    complaint = _owned_complaint_or_404(complaint_id)
    if complaint.status not in EDITABLE_STATUSES:
        flash("Only submitted or under-review reports can be edited.", "error")
        return redirect(url_for("reporting.complaint_detail", complaint_id=complaint.id)), 409

    categories = Category.query.filter(
        or_(Category.is_active.is_(True), Category.id == complaint.category_id)
    ).order_by(Category.id).all()
    form = EditComplaintForm(obj=complaint)
    form.category_id.choices = [("", "Choose an issue category")] + [
        (category.id, category.name) for category in categories
    ]

    if form.validate_on_submit():
        new_image = None
        old_image = complaint.image_filename
        try:
            new_image = save_uploaded_image(
                form.photo.data,
                current_app.config["UPLOAD_FOLDER"],
                current_app.config["MAX_IMAGE_SIZE"],
            )
        except InvalidImageUpload as error:
            form.photo.errors.append(str(error))
            return _render_report_form(
                form, categories, template="reporting/edit_report.html", complaint=complaint
            )

        category = db.session.get(Category, form.category_id.data)
        if category is None or (not category.is_active and category.id != complaint.category_id):
            _delete_saved_image(new_image)
            form.category_id.errors.append("Choose an available category.")
            return _render_report_form(
                form, categories, template="reporting/edit_report.html", complaint=complaint
            )

        complaint.title = form.title.data.strip()
        complaint.description = form.description.data.strip()
        complaint.address = form.address.data.strip()
        complaint.latitude = form.latitude.data
        complaint.longitude = form.longitude.data
        complaint.category = category
        if new_image:
            complaint.image_filename = new_image

        db.session.add(
            StatusHistory(
                complaint=complaint,
                previous_status=complaint.status,
                new_status=complaint.status,
                note="Report details updated by citizen.",
                is_public=True,
                changed_by_user_id=current_user.id,
            )
        )
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            _delete_saved_image(new_image)
            raise

        if new_image and old_image:
            _delete_saved_image(old_image)

        flash(f"Your report {complaint.public_id} has been updated.", "success")
        return redirect(url_for("reporting.complaint_detail", complaint_id=complaint.id))

    return _render_report_form(
        form, categories, template="reporting/edit_report.html", complaint=complaint
    )


@reporting.post("/citizen/reports/<int:complaint_id>/cancel")
@role_required("citizen")
def cancel_report(complaint_id):
    complaint = _owned_complaint_or_404(complaint_id)
    if complaint.status not in EDITABLE_STATUSES:
        flash("Only submitted or under-review reports can be cancelled.", "error")
        return redirect(url_for("reporting.complaint_detail", complaint_id=complaint.id)), 409

    form = CancelComplaintForm()
    if not form.validate_on_submit():
        flash("Please review your cancellation request and try again.", "error")
        return redirect(url_for("reporting.complaint_detail", complaint_id=complaint.id))

    reason = (form.reason.data or "").strip()
    note = f"Report cancelled by citizen. {reason}".strip() if reason else "Report cancelled by citizen."
    previous_status = complaint.status
    complaint.status = "cancelled"
    db.session.add(
        StatusHistory(
            complaint=complaint,
            previous_status=previous_status,
            new_status="cancelled",
            note=note,
            is_public=True,
            changed_by_user_id=current_user.id,
        )
    )
    notify_active_admins(
        event_type="complaint_cancelled",
        title=f"Report {complaint.public_id} cancelled",
        message=f"Citizen cancelled report {complaint.public_id} prior to verification.",
        complaint=complaint,
        link_url=url_for("admin.complaint_detail", complaint_id=complaint.id),
        dedupe_prefix=f"complaint_cancelled_admin:{complaint.id}",
    )
    db.session.commit()
    flash(f"Report {complaint.public_id} has been cancelled.", "info")
    return redirect(url_for("reporting.complaint_detail", complaint_id=complaint.id))


@reporting.get("/citizen/reports/<int:complaint_id>/photo")
@role_required("citizen", "admin")
def complaint_photo(complaint_id):
    if current_user.role == "admin":
        complaint = Complaint.query.filter_by(id=complaint_id).first_or_404()
    else:
        complaint = _owned_complaint_or_404(complaint_id)
    if not complaint.image_filename:
        abort(404)
    return send_private_image(current_app.config["UPLOAD_FOLDER"], complaint.image_filename)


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
    return send_private_image(current_app.config["UPLOAD_FOLDER"], photo.filename)

