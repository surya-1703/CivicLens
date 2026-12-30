from datetime import datetime, timedelta, timezone

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user
from sqlalchemy import func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload

from ..auth import role_required
from ..auth.forms import ProfileForm
from ..extensions import db
from ..models import (
    Assignment,
    Complaint,
    StatusHistory,
    TaskUpdate,
    TaskUpdatePhoto,
)
from ..notifications.service import notify_active_admins, notify_user
from ..reporting.uploads import (
    InvalidImageUpload,
    delete_uploaded_image,
    save_uploaded_image,
    send_private_image,
)
from ..tracking import build_complaint_timeline
from . import maintenance
from .forms import TaskActionForm, TaskUpdateForm, TeamSelfAvailabilityForm


TASK_STATUSES = (
    "assigned",
    "accepted",
    "in_progress",
    "awaiting_admin_verification",
    "completed",
    "resolved",
    "rejected",
)
STATUS_LABELS = {
    "assigned": "New assignment",
    "accepted": "Accepted",
    "in_progress": "In progress",
    "awaiting_admin_verification": "Awaiting admin verification",
    "completed": "Completed",
    "resolved": "Resolved",
    "rejected": "Rejected",
    "cancelled": "Cancelled",
}
PRIORITIES = ("critical", "high", "medium", "low")


def _team_id_or_404():
    team = current_user.maintenance_team
    if team is None:
        abort(404)
    return team.id


def _latest_assignment_ids():
    return (
        db.session.query(func.max(Assignment.id).label("assignment_id"))
        .group_by(Assignment.complaint_id)
        .subquery()
    )


def _current_assignments(team_id):
    latest_assignments = _latest_assignment_ids()
    return (
        Assignment.query.join(Complaint)
        .join(
            latest_assignments,
            Assignment.id == latest_assignments.c.assignment_id,
        )
        .filter(Assignment.team_id == team_id)
    )


def _assignment_or_404(complaint_id, team_id):
    return (
        _current_assignments(team_id)
        .options(
            joinedload(Assignment.team),
            joinedload(Assignment.complaint).joinedload(Complaint.reporter),
            joinedload(Assignment.complaint).joinedload(Complaint.category),
            selectinload(Assignment.task_updates).joinedload(TaskUpdate.submitted_by),
            selectinload(Assignment.task_updates).selectinload(TaskUpdate.photos),
            joinedload(Assignment.complaint)
            .selectinload(Complaint.status_history)
            .joinedload(StatusHistory.changed_by),
        )
        .filter(Complaint.id == complaint_id)
        .first_or_404()
    )


def _record_status_change(complaint, new_status, note):
    previous_status = complaint.status
    complaint.status = new_status
    history = StatusHistory(
        complaint=complaint,
        previous_status=previous_status,
        new_status=new_status,
        note=note,
        changed_by_user_id=current_user.id,
    )
    db.session.add(history)
    return history


def _save_update_photos(uploads):
    saved_filenames = []
    try:
        for upload in uploads or []:
            filename = save_uploaded_image(
                upload,
                current_app.config["UPLOAD_FOLDER"],
                current_app.config["MAX_IMAGE_SIZE"],
            )
            if filename:
                saved_filenames.append(filename)
    except InvalidImageUpload:
        _delete_saved_photos(saved_filenames)
        raise
    return saved_filenames


def _delete_saved_photos(filenames):
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    for filename in filenames:
        delete_uploaded_image(upload_folder, filename)


def _save_task_update(assignment, update_type, form, new_status=None):
    try:
        filenames = _save_update_photos(form.photos.data)
    except InvalidImageUpload as error:
        flash(str(error), "error")
        return False

    update = TaskUpdate(
        assignment=assignment,
        submitted_by_user_id=current_user.id,
        update_type=update_type,
        notes=form.notes.data.strip(),
        review_status="pending" if update_type == "completion_request" else None,
        is_public=(
            bool(form.share_with_citizen.data)
            if update_type == "progress"
            else False
        ),
    )
    update.photos = [TaskUpdatePhoto(filename=name) for name in filenames]
    db.session.add(update)
    if new_status:
        _record_status_change(
            assignment.complaint,
            new_status,
            "Maintenance team submitted a completion request for admin verification.",
        )
    try:
        db.session.flush()
        complaint = assignment.complaint
        if update_type == "progress" and update.is_public:
            notify_user(
                complaint.reporter,
                event_type="progress_updated",
                title=f"Progress update on {complaint.public_id}",
                message=f"A progress update was shared for your report {complaint.public_id}.",
                complaint=complaint,
                link_url=url_for("reporting.complaint_detail", complaint_id=complaint.id),
                dedupe_key=f"progress:{update.id}:citizen",
            )
        elif update_type == "completion_request":
            notify_active_admins(
                event_type="completion_submitted",
                title=f"Completion submitted: {complaint.public_id}",
                message=f"A maintenance team submitted completion for {complaint.public_id} awaiting verification.",
                complaint=complaint,
                link_url=url_for("admin.completion_requests"),
                dedupe_prefix=f"completion_submitted:{update.id}",
            )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        _delete_saved_photos(filenames)
        raise
    return True


def _update_form_errors(form):
    return [
        error
        for field_errors in form.errors.values()
        for error in field_errors
    ]


@maintenance.get("/dashboard")
@role_required("maintenance_team")
def dashboard():
    team_id = _team_id_or_404()
    assignments = _current_assignments(team_id)
    rows = (
        assignments.with_entities(Complaint.status, func.count(Assignment.id))
        .group_by(Complaint.status)
        .all()
    )
    counts = dict(rows)
    delayed_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        days=current_app.config.get("COMPLAINT_DELAY_DAYS", 14)
    )
    overdue = assignments.filter(
        Complaint.created_at < delayed_cutoff,
        Complaint.status.in_(("assigned", "accepted", "in_progress")),
    ).count()
    statistics = {
        "total": sum(counts.values()),
        "new": counts.get("assigned", 0),
        "accepted": counts.get("accepted", 0),
        "in_progress": counts.get("in_progress", 0),
        "completion_requests": counts.get("awaiting_admin_verification", 0),
        "completed": counts.get("completed", 0) + counts.get("resolved", 0),
        "overdue": overdue,
    }
    recent_tasks = (
        assignments.options(
            joinedload(Assignment.complaint).joinedload(Complaint.category)
        )
        .order_by(Assignment.assigned_at.desc(), Assignment.id.desc())
        .limit(6)
        .all()
    )
    return render_template(
        "maintenance/dashboard.html",
        statistics=statistics,
        recent_tasks=recent_tasks,
        status_labels=STATUS_LABELS,
    )


@maintenance.get("/tasks")
@role_required("maintenance_team")
def tasks():
    team_id = _team_id_or_404()
    status_filter = request.args.get("status", "")
    priority_filter = request.args.get("priority", "")
    search = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int) or 1
    if page < 1:
        page = 1
    if status_filter and status_filter not in TASK_STATUSES:
        abort(400, description="Choose a valid task status.")
    if priority_filter and priority_filter not in PRIORITIES:
        abort(400, description="Choose a valid task priority.")

    query = _current_assignments(team_id).options(
        joinedload(Assignment.complaint).joinedload(Complaint.category)
    )
    if status_filter:
        query = query.filter(Complaint.status == status_filter)
    if priority_filter:
        query = query.filter(Complaint.priority == priority_filter)
    if search:
        filters = [
            Complaint.title.contains(search, autoescape=True),
            Complaint.address.contains(search, autoescape=True),
        ]
        normalized_id = search.upper().removeprefix("CL-")
        if normalized_id.isdecimal():
            filters.append(Complaint.id == int(normalized_id))
        query = query.filter(or_(*filters))
    pagination = query.order_by(
        Assignment.assigned_at.desc(),
        Assignment.id.desc(),
    ).paginate(page=page, per_page=20, error_out=False)
    return render_template(
        "maintenance/tasks.html",
        assignments=pagination.items,
        pagination=pagination,
        status_labels=STATUS_LABELS,
        status_filter=status_filter,
        priority_filter=priority_filter,
        search=search,
    )


@maintenance.get("/history")
@role_required("maintenance_team")
def history():
    team_id = _team_id_or_404()
    search = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int) or 1
    if page < 1:
        page = 1
    latest_assignments = _latest_assignment_ids()
    query = (
        Assignment.query.join(Complaint)
        .outerjoin(
            latest_assignments,
            Assignment.id == latest_assignments.c.assignment_id,
        )
        .options(
            joinedload(Assignment.complaint).joinedload(Complaint.category)
        )
        .filter(
            Assignment.team_id == team_id,
            or_(
                latest_assignments.c.assignment_id.is_(None),
                Complaint.status.in_(("completed", "resolved", "rejected", "cancelled")),
            ),
        )
    )
    if search:
        filters = [
            Complaint.title.contains(search, autoescape=True),
            Complaint.address.contains(search, autoescape=True),
        ]
        normalized_id = search.upper().removeprefix("CL-")
        if normalized_id.isdecimal():
            filters.append(Complaint.id == int(normalized_id))
        query = query.filter(or_(*filters))
    pagination = query.order_by(
        Assignment.assigned_at.desc(), Assignment.id.desc()
    ).paginate(page=page, per_page=20, error_out=False)
    return render_template(
        "maintenance/history.html",
        assignments=pagination.items,
        pagination=pagination,
        search=search,
        status_labels=STATUS_LABELS,
    )


@maintenance.get("/tasks/<int:complaint_id>")
@role_required("maintenance_team")
def task_detail(complaint_id):
    assignment = _assignment_or_404(complaint_id, _team_id_or_404())
    last_review = next(
        (
            update
            for update in reversed(assignment.task_updates)
            if update.update_type == "completion_request" and update.review_status in {"approved", "returned"}
        ),
        None,
    )
    return render_template(
        "maintenance/task_detail.html",
        assignment=assignment,
        complaint=assignment.complaint,
        last_review=last_review,
        timeline=build_complaint_timeline(
            assignment.complaint,
            include_private=True,
            assignment=assignment,
            since=assignment.assigned_at,
        ),
        status_labels=STATUS_LABELS,
        action_form=TaskActionForm(),
        progress_form=TaskUpdateForm(),
        completion_form=TaskUpdateForm(),
    )


@maintenance.post("/tasks/<int:complaint_id>/accept")
@role_required("maintenance_team")
def accept_task(complaint_id):
    assignment = _assignment_or_404(complaint_id, _team_id_or_404())
    form = TaskActionForm()
    if not form.validate_on_submit():
        abort(400, description="Submit the task acceptance form to continue.")
    if assignment.complaint.status != "assigned":
        abort(409, description="Only new assignments can be accepted.")
    history = _record_status_change(
        assignment.complaint,
        "accepted",
        f"{current_user.full_name} accepted this assignment.",
    )
    db.session.flush()
    notify_active_admins(
        event_type="work_accepted",
        title=f"Assignment accepted: {assignment.complaint.public_id}",
        message=f"The assigned maintenance team accepted report {assignment.complaint.public_id}.",
        complaint=assignment.complaint,
        link_url=url_for("admin.complaint_detail", complaint_id=assignment.complaint.id),
        dedupe_prefix=f"accepted:{history.id}",
    )
    db.session.commit()
    flash("Task accepted. You can start work when ready.", "success")
    return redirect(url_for("maintenance.task_detail", complaint_id=complaint_id))


@maintenance.post("/tasks/<int:complaint_id>/start")
@role_required("maintenance_team")
def start_task(complaint_id):
    assignment = _assignment_or_404(complaint_id, _team_id_or_404())
    form = TaskActionForm()
    if not form.validate_on_submit():
        abort(400, description="Submit the task start form to continue.")
    if assignment.complaint.status != "accepted":
        abort(409, description="Accept this task before starting work.")
    history = _record_status_change(
        assignment.complaint,
        "in_progress",
        f"{current_user.full_name} started work on this assignment.",
    )
    db.session.flush()
    notify_user(
        assignment.complaint.reporter,
        event_type="work_started",
        title=f"Work started on {assignment.complaint.public_id}",
        message=f"Work has started on your report {assignment.complaint.public_id}.",
        complaint=assignment.complaint,
        link_url=url_for("reporting.complaint_detail", complaint_id=assignment.complaint.id),
        dedupe_key=f"started:{history.id}:citizen",
    )
    db.session.commit()
    flash("Task marked in progress.", "success")
    return redirect(url_for("maintenance.task_detail", complaint_id=complaint_id))


@maintenance.post("/tasks/<int:complaint_id>/progress")
@role_required("maintenance_team")
def add_progress(complaint_id):
    assignment = _assignment_or_404(complaint_id, _team_id_or_404())
    if assignment.complaint.status != "in_progress":
        abort(409, description="Progress updates are only available for active work.")
    form = TaskUpdateForm()
    if not form.validate_on_submit():
        flash(" ".join(_update_form_errors(form)) or "Enter valid work notes.", "error")
        return redirect(url_for("maintenance.task_detail", complaint_id=complaint_id))
    if _save_task_update(assignment, "progress", form):
        flash("Your progress update has been saved.", "success")
    return redirect(url_for("maintenance.task_detail", complaint_id=complaint_id))


@maintenance.post("/tasks/<int:complaint_id>/completion-request")
@role_required("maintenance_team")
def request_completion(complaint_id):
    assignment = _assignment_or_404(complaint_id, _team_id_or_404())
    if assignment.complaint.status != "in_progress":
        abort(409, description="Only in-progress tasks can be submitted for review.")
    form = TaskUpdateForm()
    if not form.validate_on_submit():
        flash(
            " ".join(_update_form_errors(form))
            or "Enter completion notes before submitting for review.",
            "error",
        )
        return redirect(url_for("maintenance.task_detail", complaint_id=complaint_id))
    if _save_task_update(
        assignment,
        "completion_request",
        form,
        new_status="awaiting_admin_verification",
    ):
        flash("Completion request sent to an administrator for verification.", "success")
    return redirect(url_for("maintenance.task_detail", complaint_id=complaint_id))


@maintenance.get("/tasks/<int:complaint_id>/original-photo")
@role_required("maintenance_team")
def original_photo(complaint_id):
    assignment = (
        _current_assignments(_team_id_or_404())
        .filter(Complaint.id == complaint_id)
        .first_or_404()
    )
    filename = assignment.complaint.image_filename
    if not filename:
        abort(404)
    return _private_image(filename)


@maintenance.get("/task-photos/<int:photo_id>")
@role_required("maintenance_team")
def task_photo(photo_id):
    team_id = _team_id_or_404()
    latest_assignments = _latest_assignment_ids()
    photo = (
        TaskUpdatePhoto.query.join(TaskUpdate)
        .join(TaskUpdate.assignment)
        .join(Assignment.complaint)
        .join(
            latest_assignments,
            Assignment.id == latest_assignments.c.assignment_id,
        )
        .filter(
            TaskUpdatePhoto.id == photo_id,
            Assignment.team_id == team_id,
        )
        .first_or_404()
    )
    return _private_image(photo.filename)


def _private_image(filename):
    return send_private_image(current_app.config["UPLOAD_FOLDER"], filename)


@maintenance.route("/profile", methods=["GET", "POST"])
@role_required("maintenance_team")
def profile():
    form = ProfileForm(obj=current_user)
    team = current_user.maintenance_team
    availability_form = TeamSelfAvailabilityForm()
    if form.validate_on_submit():
        current_user.full_name = form.full_name.data.strip()
        current_user.phone = form.phone.data.strip()
        if team:
            team.name = current_user.full_name
            team.phone = current_user.phone
        db.session.commit()
        flash("Your profile has been updated.", "success")
        return redirect(url_for("maintenance.profile"))
    return render_template(
        "maintenance/profile.html",
        form=form,
        team=team,
        availability_form=availability_form,
    )


@maintenance.post("/profile/availability")
@role_required("maintenance_team")
def toggle_availability():
    team = current_user.maintenance_team
    if team is None:
        abort(404)
    form = TeamSelfAvailabilityForm()
    if not form.validate_on_submit():
        abort(400, description="Submit the availability form to continue.")
    team.is_active = not team.is_active
    db.session.commit()
    state = "available" if team.is_active else "unavailable"
    flash(f"Your team is now marked {state} for new assignments.", "success")
    return redirect(url_for("maintenance.profile"))

