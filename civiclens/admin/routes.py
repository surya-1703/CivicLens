from datetime import date, datetime, time, timedelta, timezone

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
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from wtforms.fields.choices import SelectChoice

from ..auth import role_required
from ..extensions import db
from ..models import (
    COMPLAINT_STATUSES,
    Assignment,
    Category,
    Complaint,
    MaintenanceTeam,
    StatusHistory,
    TaskUpdate,
    TaskUpdatePhoto,
    User,
)
from ..notifications.service import notify_user
from ..reporting.uploads import send_private_image
from ..tracking import build_complaint_timeline
from .forms import (
    AdminProfileForm,
    CategoryForm,
    CategoryToggleForm,
    CompletionReviewForm,
    ComplaintAssignmentForm,
    ComplaintPriorityForm,
    ComplaintStatusForm,
    MaintenancePasswordResetForm,
    TeamAvailabilityForm,
)


admin = Blueprint("admin", __name__, url_prefix="/admin")

STATUS_LABELS = {
    "submitted": "New",
    "under_review": "Under review",
    "verified": "Verified",
    "assigned": "Assigned",
    "accepted": "Accepted",
    "in_progress": "In progress",
    "awaiting_admin_verification": "Awaiting admin verification",
    "completed": "Completed",
    "resolved": "Resolved",
    "rejected": "Rejected",
    "cancelled": "Cancelled",
}

STATUS_TRANSITIONS = {
    "submitted": ("under_review", "rejected"),
    "under_review": ("verified", "rejected"),
    "verified": ("under_review", "rejected"),
    "assigned": ("in_progress", "under_review", "rejected"),
    "accepted": ("in_progress", "rejected"),
    "in_progress": ("rejected",),
    "awaiting_admin_verification": (),
    "completed": ("in_progress",),
    "resolved": ("in_progress", "completed"),
    "rejected": ("under_review",),
    "cancelled": (),
}

SORT_OPTIONS = {"newest", "oldest", "priority", "status", "title", "updated", "delayed"}
PRIORITY_ORDER = case(
    (Complaint.priority == "critical", 0),
    (Complaint.priority == "high", 1),
    (Complaint.priority == "medium", 2),
    (Complaint.priority == "low", 3),
    else_=4,
)


def _complaint_query():
    return (
        Complaint.query.options(
            joinedload(Complaint.reporter),
            joinedload(Complaint.category),
        )
        .join(Complaint.reporter)
        .join(Complaint.category)
    )


def _status_counts():
    return dict(
        db.session.query(Complaint.status, func.count(Complaint.id))
        .group_by(Complaint.status)
        .all()
    )


def _dashboard_statistics():
    counts = _status_counts()
    completed = counts.get("completed", 0) + counts.get("resolved", 0)
    delayed_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        days=current_app.config.get("COMPLAINT_DELAY_DAYS", 14)
    )
    delayed = Complaint.query.filter(
        Complaint.created_at < delayed_cutoff,
        Complaint.status.notin_(("resolved", "completed", "rejected", "cancelled")),
    ).count()
    return {
        "total": sum(counts.values()),
        "new": counts.get("submitted", 0),
        "under_review": counts.get("under_review", 0),
        "verified": counts.get("verified", 0),
        "assigned": counts.get("assigned", 0),
        "completion_requests": counts.get("awaiting_admin_verification", 0),
        "in_progress": counts.get("in_progress", 0),
        "completed": completed,
        "rejected": counts.get("rejected", 0),
        "cancelled": counts.get("cancelled", 0),
        "delayed": delayed,
    }


def _category_statistics():
    rows = (
        db.session.query(Category.name, func.count(Complaint.id))
        .outerjoin(Complaint, Complaint.category_id == Category.id)
        .group_by(Category.id, Category.name)
        .order_by(func.count(Complaint.id).desc(), Category.name.asc())
        .all()
    )
    maximum = max((row[1] for row in rows), default=0)
    return [
        {
            "name": name,
            "count": count,
            "percent": round(count * 100 / maximum) if maximum else 0,
        }
        for name, count in rows
    ]


def render_admin_dashboard():
    statistics = _dashboard_statistics()
    recent_complaints = (
        _complaint_query()
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .limit(8)
        .all()
    )
    return render_template(
        "admin/dashboard.html",
        statistics=statistics,
        category_statistics=_category_statistics(),
        recent_complaints=recent_complaints,
        status_labels=STATUS_LABELS,
        delay_days=current_app.config.get("COMPLAINT_DELAY_DAYS", 14),
    )


@admin.get("/dashboard")
@role_required("admin")
def dashboard():
    return render_admin_dashboard()


def _parse_iso_date(param_name):
    value = request.args.get(param_name, "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        abort(400, description=f"Enter a valid {param_name.replace('_', ' ')}.")


def _render_complaints(pending_verification=False):
    status_filter = request.args.get("status", "")
    priority_filter = request.args.get("priority", "")
    category_filter = request.args.get("category", "")
    delayed_filter = request.args.get("delayed", "")
    unassigned_filter = request.args.get("unassigned", "")
    from_date = _parse_iso_date("from_date")
    to_date = _parse_iso_date("to_date")
    search = request.args.get("q", "").strip()
    sort = request.args.get("sort", "newest")

    if status_filter and status_filter not in COMPLAINT_STATUSES:
        abort(400, description="Choose a valid complaint status.")
    if priority_filter and priority_filter not in {"low", "medium", "high", "critical"}:
        abort(400, description="Choose a valid complaint priority.")
    if sort not in SORT_OPTIONS:
        abort(400, description="Choose a valid sort order.")
    if delayed_filter not in ("", "1"):
        abort(400, description="Choose a valid delay filter.")
    if unassigned_filter not in ("", "1"):
        abort(400, description="Choose a valid assignment filter.")
    if from_date and to_date and from_date > to_date:
        abort(400, description="The start date must not be after the end date.")

    category_id = None
    if category_filter:
        try:
            category_id = int(category_filter)
        except ValueError:
            abort(400, description="Choose a valid complaint category.")

    query = _complaint_query()
    if pending_verification:
        query = query.filter(
            Complaint.status.in_(
                ("submitted", "under_review", "awaiting_admin_verification")
            )
        )
    delay_days = current_app.config.get("COMPLAINT_DELAY_DAYS", 14)
    delayed_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        days=delay_days
    )
    if delayed_filter == "1":
        query = query.filter(
            Complaint.created_at < delayed_cutoff,
            Complaint.status.notin_(("resolved", "completed", "rejected", "cancelled")),
        )
    if unassigned_filter == "1":
        assigned_ids = db.session.query(Assignment.complaint_id).distinct()
        query = query.filter(
            Complaint.id.notin_(assigned_ids),
            Complaint.status.notin_(("resolved", "completed", "rejected", "cancelled")),
        )
    if status_filter:
        query = query.filter(Complaint.status == status_filter)
    if priority_filter:
        query = query.filter(Complaint.priority == priority_filter)
    if category_id is not None:
        query = query.filter(Complaint.category_id == category_id)
    if from_date:
        query = query.filter(Complaint.created_at >= datetime.combine(from_date, time.min))
    if to_date and to_date != date.max:
        query = query.filter(
            Complaint.created_at < datetime.combine(to_date + timedelta(days=1), time.min)
        )
    if search:
        search_filters = [
            Complaint.title.contains(search, autoescape=True),
            Complaint.description.contains(search, autoescape=True),
            Complaint.address.contains(search, autoescape=True),
            User.full_name.contains(search, autoescape=True),
            User.email.contains(search, autoescape=True),
        ]
        normalized_id = search.upper().removeprefix("CL-")
        if normalized_id.isdecimal():
            search_filters.append(Complaint.id == int(normalized_id))
        query = query.filter(or_(*search_filters))

    if sort == "newest":
        query = query.order_by(Complaint.created_at.desc(), Complaint.id.desc())
    elif sort == "oldest":
        query = query.order_by(Complaint.created_at.asc(), Complaint.id.asc())
    elif sort == "updated":
        query = query.order_by(Complaint.updated_at.desc(), Complaint.id.desc())
    elif sort == "delayed":
        query = query.order_by(
            case(
                (Complaint.status.in_(("resolved", "completed", "rejected", "cancelled")), 1),
                else_=0,
            ),
            Complaint.created_at.asc(),
        )
    elif sort == "priority":
        query = query.order_by(PRIORITY_ORDER, Complaint.created_at.desc())
    elif sort == "status":
        query = query.order_by(Complaint.status.asc(), Complaint.created_at.desc())
    else:
        query = query.order_by(Complaint.title.asc(), Complaint.id.asc())

    page = request.args.get("page", 1, type=int)
    if page is None or page < 1:
        abort(400, description="Choose a valid page number.")
    complaints = query.paginate(page=page, per_page=20, error_out=False)
    return render_template(
        "admin/complaints.html",
        complaints=complaints,
        categories=Category.query.order_by(Category.name).all(),
        statuses=STATUS_LABELS,
        status_filter=status_filter,
        priority_filter=priority_filter,
        category_filter=category_filter,
        unassigned_filter=unassigned_filter,
        from_date=request.args.get("from_date", ""),
        to_date=request.args.get("to_date", ""),
        search=search,
        sort=sort,
        pending_verification=pending_verification,
        delayed_filter=delayed_filter,
        delayed_cutoff=delayed_cutoff,
        delay_days=delay_days,
    )


@admin.get("/complaints")
@role_required("admin")
def complaints():
    return _render_complaints()


@admin.get("/verification")
@role_required("admin")
def pending_verification():
    return _render_complaints(pending_verification=True)


def _complaint_or_404(complaint_id):
    return (
        Complaint.query.options(
            joinedload(Complaint.reporter),
            joinedload(Complaint.category),
            selectinload(Complaint.status_history).joinedload(
                StatusHistory.changed_by
            ),
            selectinload(Complaint.assignments)
            .joinedload(Assignment.team)
            .joinedload(MaintenanceTeam.user),
            selectinload(Complaint.assignments).joinedload(Assignment.assigned_by),
            selectinload(Complaint.assignments)
            .selectinload(Assignment.task_updates)
            .joinedload(TaskUpdate.submitted_by),
            selectinload(Complaint.assignments)
            .selectinload(Assignment.task_updates)
            .selectinload(TaskUpdate.photos),
        )
        .filter_by(id=complaint_id)
        .first_or_404()
    )


def _available_teams(category_id=None):
    query = (
        MaintenanceTeam.query.options(
            joinedload(MaintenanceTeam.user),
            joinedload(MaintenanceTeam.specialization),
        )
        .outerjoin(MaintenanceTeam.user)
        .filter(
            MaintenanceTeam.is_active.is_(True),
            or_(MaintenanceTeam.user_id.is_(None), User.is_active.is_(True)),
        )
    )
    if category_id is not None:
        query = query.filter(
            or_(
                MaintenanceTeam.category_id.is_(None),
                MaintenanceTeam.category_id == category_id,
            )
        )
    return query.order_by(MaintenanceTeam.name).all()


@admin.get("/complaints/<int:complaint_id>")
@role_required("admin")
def complaint_detail(complaint_id):
    complaint = _complaint_or_404(complaint_id)
    status_form = ComplaintStatusForm()
    transitions = STATUS_TRANSITIONS.get(complaint.status, ())
    status_form.status.choices = [
        SelectChoice(status, STATUS_LABELS[status]) for status in transitions
    ]
    priority_form = ComplaintPriorityForm()
    priority_form.priority.data = complaint.priority
    teams = _available_teams(complaint.category_id)
    assignment_form = ComplaintAssignmentForm()
    assignment_form.team_id.choices = [
        SelectChoice("", "Choose a maintenance team")
    ] + [SelectChoice(str(team.id), team.name) for team in teams]
    if request.method == "GET" and transitions:
        status_form.status.data = transitions[0]

    return render_template(
        "admin/complaint_detail.html",
        complaint=complaint,
        timeline=build_complaint_timeline(complaint, include_private=True),
        status_form=status_form,
        priority_form=priority_form,
        assignment_form=assignment_form,
        available_teams=teams,
        status_labels=STATUS_LABELS,
        transitions=transitions,
    )


@admin.post("/complaints/<int:complaint_id>/status")
@role_required("admin")
def update_complaint_status(complaint_id):
    complaint = db.get_or_404(Complaint, complaint_id)
    form = ComplaintStatusForm()
    allowed_statuses = STATUS_TRANSITIONS.get(complaint.status, ())
    form.status.choices = [
        SelectChoice(status, STATUS_LABELS[status]) for status in allowed_statuses
    ]
    if not form.validate_on_submit():
        errors = [
            error
            for field_errors in form.errors.values()
            for error in field_errors
        ]
        flash(
            " ".join(errors)
            or "Choose a valid next status and provide any required reason.",
            "error",
        )
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))
    if form.status.data not in allowed_statuses:
        abort(400, description="That status change is not allowed.")
    if form.status.data == "in_progress" and not complaint.assignments:
        flash("Assign this complaint to a maintenance team before starting work.", "error")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))

    previous_status = complaint.status
    new_status = form.status.data
    note = (form.reason.data or "").strip()
    if not note:
        note = f"Status changed to {STATUS_LABELS[new_status]} by an administrator."
    complaint.status = new_status
    history = StatusHistory(
        complaint=complaint,
        previous_status=previous_status,
        new_status=new_status,
        note=note,
        is_public=form.share_with_citizen.data,
        changed_by_user_id=current_user.id,
    )
    db.session.add(history)
    db.session.flush()
    if new_status in {"verified", "rejected", "resolved", "completed", "under_review"}:
        event_map = {
            "verified": "complaint_verified",
            "rejected": "complaint_rejected",
            "resolved": "complaint_resolved",
            "completed": "complaint_resolved",
            "under_review": "complaint_under_review",
        }
        notify_user(
            complaint.reporter,
            event_type=event_map[new_status],
            title=f"Report {complaint.public_id} updated: {STATUS_LABELS[new_status]}",
            message=f"The status of your report {complaint.public_id} changed to {STATUS_LABELS[new_status]}.",
            complaint=complaint,
            link_url=url_for("reporting.complaint_detail", complaint_id=complaint.id),
            dedupe_key=f"status:{history.id}:citizen",
        )
    db.session.commit()
    flash(f"Complaint status updated to {STATUS_LABELS[new_status]}.", "success")
    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin.post("/complaints/<int:complaint_id>/priority")
@role_required("admin")
def update_complaint_priority(complaint_id):
    complaint = db.get_or_404(Complaint, complaint_id)
    form = ComplaintPriorityForm()
    if not form.validate_on_submit():
        flash("Choose a valid priority.", "error")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))

    old_priority = complaint.priority
    new_priority = form.priority.data
    if old_priority != new_priority:
        complaint.priority = new_priority
        db.session.add(
            StatusHistory(
                complaint=complaint,
                previous_status=complaint.status,
                new_status=complaint.status,
                note=f"Priority changed from {old_priority.title()} to {new_priority.title()}.",
                is_public=False,
                changed_by_user_id=current_user.id,
            )
        )
        db.session.commit()
    flash("Complaint priority updated.", "success")
    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin.post("/complaints/<int:complaint_id>/assign")
@role_required("admin")
def assign_complaint(complaint_id):
    complaint = db.get_or_404(Complaint, complaint_id)
    teams = _available_teams(complaint.category_id)
    form = ComplaintAssignmentForm()
    form.team_id.choices = [
        SelectChoice("", "Choose a maintenance team")
    ] + [SelectChoice(str(team.id), team.name) for team in teams]
    if complaint.status != "verified":
        flash("Only verified complaints can be assigned to a team.", "error")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 409
    if not form.validate_on_submit():
        flash("Choose an available team and review the assignment notes.", "error")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))

    team = next((team for team in teams if team.id == form.team_id.data), None)
    if team is None:
        flash("That maintenance team is no longer available for assignment.", "error")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 409

    note = (form.notes.data or "").strip()
    assignment = Assignment(
        complaint=complaint,
        team=team,
        assigned_by_user_id=current_user.id,
        notes=note or None,
    )
    status_note = f"Assigned to {team.name}."
    if note:
        status_note = f"{status_note} {note}"
    db.session.add_all(
        [
            assignment,
            StatusHistory(
                complaint=complaint,
                previous_status=complaint.status,
                new_status="assigned",
                note=status_note,
                changed_by_user_id=current_user.id,
            ),
        ]
    )
    complaint.status = "assigned"
    db.session.flush()
    notify_user(
        complaint.reporter,
        event_type="team_assigned",
        title=f"Team assigned to {complaint.public_id}",
        message=f"A maintenance team has been assigned to work on your report {complaint.public_id}.",
        complaint=complaint,
        link_url=url_for("reporting.complaint_detail", complaint_id=complaint.id),
        dedupe_key=f"assigned:{assignment.id}:citizen",
    )
    if team.user is not None:
        notify_user(
            team.user,
            event_type="team_assigned",
            title=f"New task assigned: {complaint.public_id}",
            message=f"Report {complaint.public_id} has been assigned to your team.",
            complaint=complaint,
            link_url=url_for("maintenance.task_detail", complaint_id=complaint.id),
            dedupe_key=f"assigned:{assignment.id}:team",
        )
    db.session.commit()
    flash(f"Complaint assigned to {team.name}.", "success")
    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin.get("/assignments")
@role_required("admin")
def assignments():
    assigned_records = (
        Assignment.query.options(
            joinedload(Assignment.team),
            joinedload(Assignment.assigned_by),
            joinedload(Assignment.complaint)
            .joinedload(Complaint.reporter),
            joinedload(Assignment.complaint)
            .joinedload(Complaint.category),
        )
        .order_by(Assignment.assigned_at.desc(), Assignment.id.desc())
        .all()
    )
    current_assignments = {}
    for assignment in assigned_records:
        current_assignments.setdefault(assignment.complaint_id, assignment.id)
    return render_template(
        "admin/assignments.html",
        assignments=assigned_records,
        current_assignments=current_assignments,
        status_labels=STATUS_LABELS,
    )


@admin.get("/teams")
@role_required("admin")
def maintenance_teams():
    teams = (
        MaintenanceTeam.query.options(
            joinedload(MaintenanceTeam.user),
            joinedload(MaintenanceTeam.specialization),
        )
        .order_by(MaintenanceTeam.is_active.desc(), MaintenanceTeam.name.asc())
        .all()
    )
    latest_assignments = _latest_assignment_ids()
    workload_rows = (
        db.session.query(
            Assignment.team_id,
            Complaint.status,
            func.count(Assignment.id),
        )
        .join(latest_assignments, Assignment.id == latest_assignments.c.assignment_id)
        .join(Complaint, Assignment.complaint_id == Complaint.id)
        .group_by(Assignment.team_id, Complaint.status)
        .all()
    )
    workload = {
        team.id: {"active": 0, "awaiting": 0, "resolved": 0, "total": 0}
        for team in teams
    }
    for team_id, status, count in workload_rows:
        bucket = workload.get(team_id)
        if bucket is None:
            continue
        bucket["total"] += count
        if status in {"assigned", "accepted", "in_progress"}:
            bucket["active"] += count
        elif status == "awaiting_admin_verification":
            bucket["awaiting"] += count
        elif status in {"completed", "resolved"}:
            bucket["resolved"] += count
    return render_template(
        "admin/teams.html",
        teams=teams,
        workload=workload,
        team_forms={team.id: TeamAvailabilityForm() for team in teams},
        account_forms={team.id: TeamAvailabilityForm() for team in teams},
        password_forms={
            team.id: MaintenancePasswordResetForm() for team in teams
        },
    )


@admin.post("/teams/<int:team_id>/availability")
@role_required("admin")
def update_team_availability(team_id):
    team = db.get_or_404(MaintenanceTeam, team_id)
    form = TeamAvailabilityForm()
    if not form.validate_on_submit():
        abort(400, description="Submit the team availability form to continue.")
    team.is_active = not team.is_active
    db.session.commit()
    state = "available" if team.is_active else "unavailable"
    flash(f"{team.name} is now {state} for assignments.", "success")
    return redirect(url_for("admin.maintenance_teams"))


@admin.post("/teams/<int:team_id>/account")
@role_required("admin")
def update_team_account(team_id):
    team = db.get_or_404(MaintenanceTeam, team_id)
    form = TeamAvailabilityForm()
    if team.user is None:
        abort(404, description="This team does not have a maintenance login.")
    if not form.validate_on_submit():
        abort(400, description="Submit the account access form to continue.")

    team.user.is_active = not team.user.is_active
    db.session.commit()
    state = "active" if team.user.is_active else "inactive"
    flash(f"{team.name}'s maintenance login is now {state}.", "success")
    return redirect(url_for("admin.maintenance_teams"))


@admin.post("/teams/<int:team_id>/password")
@role_required("admin")
def reset_team_password(team_id):
    team = db.get_or_404(MaintenanceTeam, team_id)
    if team.user is None:
        abort(404, description="This team does not have a maintenance login.")
    form = MaintenancePasswordResetForm()
    if not form.validate_on_submit():
        errors = [
            error
            for field_errors in form.errors.values()
            for error in field_errors
        ]
        flash(" ".join(errors) or "Enter a valid new password.", "error")
        return redirect(url_for("admin.maintenance_teams"))

    team.user.set_password(form.password.data)
    db.session.commit()
    flash(f"{team.name}'s password has been reset.", "success")
    return redirect(url_for("admin.maintenance_teams"))


def _latest_assignment_ids():
    return (
        db.session.query(
            func.max(Assignment.id).label("assignment_id"),
        )
        .group_by(Assignment.complaint_id)
        .subquery()
    )


@admin.get("/completion-requests")
@role_required("admin")
def completion_requests():
    latest_assignments = _latest_assignment_ids()
    updates = (
        TaskUpdate.query.options(
            joinedload(TaskUpdate.submitted_by),
            joinedload(TaskUpdate.assignment)
            .joinedload(Assignment.team)
            .joinedload(MaintenanceTeam.user),
            joinedload(TaskUpdate.assignment)
            .joinedload(Assignment.complaint)
            .joinedload(Complaint.reporter),
            selectinload(TaskUpdate.photos),
        )
        .join(TaskUpdate.assignment)
        .join(Assignment.complaint)
        .join(
            latest_assignments,
            Assignment.id == latest_assignments.c.assignment_id,
        )
        .filter(
            TaskUpdate.update_type == "completion_request",
            TaskUpdate.review_status == "pending",
            Complaint.status == "awaiting_admin_verification",
        )
        .order_by(TaskUpdate.created_at.asc(), TaskUpdate.id.asc())
        .all()
    )
    return render_template(
        "admin/completion_requests.html",
        updates=updates,
        status_labels=STATUS_LABELS,
        review_forms={
            update.id: CompletionReviewForm() for update in updates
        },
    )


@admin.post("/completion-requests/<int:update_id>/review")
@role_required("admin")
def review_completion_request(update_id):
    update = (
        TaskUpdate.query.options(
            joinedload(TaskUpdate.assignment).joinedload(Assignment.complaint),
        )
        .filter_by(
            id=update_id,
            update_type="completion_request",
            review_status="pending",
        )
        .first_or_404()
    )
    complaint = update.assignment.complaint
    latest_assignment_id = (
        db.session.query(func.max(Assignment.id))
        .filter_by(complaint_id=complaint.id)
        .scalar()
    )
    if (
        complaint.status != "awaiting_admin_verification"
        or update.assignment_id != latest_assignment_id
    ):
        abort(409, description="This completion request is no longer awaiting review.")

    form = CompletionReviewForm()
    if not form.validate_on_submit():
        errors = [
            error
            for field_errors in form.errors.values()
            for error in field_errors
        ]
        flash(" ".join(errors) or "Choose a valid review decision.", "error")
        return redirect(url_for("admin.completion_requests"))

    reason = (form.reason.data or "").strip()
    previous_status = complaint.status
    if form.decision.data == "approve":
        complaint.status = "resolved"
        update.review_status = "approved"
        update.review_note = reason or None
        update.is_public = form.share_with_citizen.data
        history_note = "Completion request approved; complaint resolved."
        if reason:
            history_note = f"{history_note} {reason}"
        message = "Completion approved; the complaint is resolved."
    else:
        complaint.status = "in_progress"
        update.review_status = "returned"
        update.review_note = reason
        update.is_public = False
        history_note = f"Completion request returned for further work. {reason}"
        message = "Completion request returned to the team for further work."

    update.reviewed_by_user_id = current_user.id
    update.reviewed_at = db.func.now()
    db.session.add(
        StatusHistory(
            complaint=complaint,
            previous_status=previous_status,
            new_status=complaint.status,
            note=history_note,
            changed_by_user_id=current_user.id,
        )
    )
    db.session.flush()
    team_user = update.assignment.team.user if update.assignment.team else None
    if form.decision.data == "approve":
        notify_user(
            complaint.reporter,
            event_type="complaint_resolved",
            title=f"Report {complaint.public_id} resolved",
            message=f"Your report {complaint.public_id} has been verified as resolved.",
            complaint=complaint,
            link_url=url_for("reporting.complaint_detail", complaint_id=complaint.id),
            dedupe_key=f"completion_approved:{update.id}:citizen",
        )
        if team_user is not None:
            notify_user(
                team_user,
                event_type="completion_approved",
                title=f"Completion approved: {complaint.public_id}",
                message=f"Your completion submission for {complaint.public_id} was approved.",
                complaint=complaint,
                link_url=url_for("maintenance.task_detail", complaint_id=complaint.id),
                dedupe_key=f"completion_approved:{update.id}:team",
            )
    else:
        if team_user is not None:
            notify_user(
                team_user,
                event_type="completion_returned",
                title=f"Completion returned: {complaint.public_id}",
                message=f"Additional work was requested for {complaint.public_id}. Open the task to review feedback.",
                complaint=complaint,
                link_url=url_for("maintenance.task_detail", complaint_id=complaint.id),
                dedupe_key=f"completion_returned:{update.id}:team",
            )
    db.session.commit()
    flash(message, "success")
    return redirect(url_for("admin.completion_requests"))


@admin.get("/task-photos/<int:photo_id>")
@role_required("admin")
def task_photo(photo_id):
    photo = db.get_or_404(TaskUpdatePhoto, photo_id)
    return send_private_image(current_app.config["UPLOAD_FOLDER"], photo.filename)


@admin.route("/categories", methods=["GET", "POST"])
@role_required("admin")
def categories():
    create_form = CategoryForm()
    if create_form.validate_on_submit():
        name = create_form.name.data.strip()
        description = (create_form.description.data or "").strip() or None
        existing = Category.query.filter(func.lower(Category.name) == name.lower()).first()
        if existing:
            flash("A category with that name already exists.", "error")
            return redirect(url_for("admin.categories")), 409
        category = Category(name=name, description=description, is_active=True)
        db.session.add(category)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("A category with that name already exists.", "error")
            return redirect(url_for("admin.categories")), 409
        flash(f"Category '{category.name}' added.", "success")
        return redirect(url_for("admin.categories"))

    category_rows = (
        db.session.query(Category, func.count(Complaint.id))
        .outerjoin(Complaint, Complaint.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.is_active.desc(), Category.name.asc())
        .all()
    )
    return render_template(
        "admin/categories.html",
        category_rows=category_rows,
        create_form=create_form,
        edit_forms={
            category.id: CategoryForm(obj=category) for category, _count in category_rows
        },
        toggle_forms={
            category.id: CategoryToggleForm() for category, _count in category_rows
        },
    )


@admin.post("/categories/<int:category_id>/edit")
@role_required("admin")
def edit_category(category_id):
    category = db.get_or_404(Category, category_id)
    form = CategoryForm()
    if not form.validate_on_submit():
        flash("Enter a valid category name (2–80 characters).", "error")
        return redirect(url_for("admin.categories"))
    name = form.name.data.strip()
    duplicate = Category.query.filter(
        func.lower(Category.name) == name.lower(),
        Category.id != category.id,
    ).first()
    if duplicate:
        flash("Another category already uses that name.", "error")
        return redirect(url_for("admin.categories")), 409
    category.name = name
    category.description = (form.description.data or "").strip() or None
    db.session.commit()
    flash(f"Category updated to '{category.name}'.", "success")
    return redirect(url_for("admin.categories"))


@admin.post("/categories/<int:category_id>/toggle")
@role_required("admin")
def toggle_category(category_id):
    category = db.get_or_404(Category, category_id)
    form = CategoryToggleForm()
    if not form.validate_on_submit():
        abort(400, description="Submit the category toggle form to continue.")
    category.is_active = not category.is_active
    db.session.commit()
    state = "active" if category.is_active else "inactive"
    flash(f"Category '{category.name}' is now {state}.", "success")
    return redirect(url_for("admin.categories"))


@admin.get("/analytics")
@role_required("admin")
def analytics():
    return render_template(
        "admin/analytics.html",
        statistics=_dashboard_statistics(),
        category_statistics=_category_statistics(),
        status_labels=STATUS_LABELS,
    )


@admin.route("/profile", methods=["GET", "POST"])
@role_required("admin")
def profile():
    form = AdminProfileForm(obj=current_user)
    if form.validate_on_submit():
        current_user.full_name = form.full_name.data.strip()
        current_user.phone = (form.phone.data or "").strip() or None
        db.session.commit()
        flash("Your profile has been updated.", "success")
        return redirect(url_for("admin.profile"))
    return render_template("admin/profile.html", form=form)

