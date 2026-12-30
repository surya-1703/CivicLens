from datetime import date, datetime, time, timedelta

from flask import abort, jsonify, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.orm import joinedload

from ..auth import role_required
from ..extensions import db
from ..models import (
    COMPLAINT_STATUSES,
    Assignment,
    Category,
    Complaint,
    MaintenanceTeam,
)
from . import maps


PRIORITIES = ("low", "medium", "high", "critical")
STATUS_LABELS = {
    "submitted": "Submitted",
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


@maps.errorhandler(400)
def invalid_map_filter(error):
    return jsonify(error=error.description), 400


def _parse_filter_date(parameter):
    value = request.args.get(parameter, "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        abort(400, description=f"Enter a valid {parameter.replace('_', ' ')}.")


def _map_complaint_query():
    query = (
        Complaint.query.options(joinedload(Complaint.category))
        .filter(
            Complaint.latitude.isnot(None),
            Complaint.longitude.isnot(None),
            Complaint.latitude.between(-90, 90),
            Complaint.longitude.between(-180, 180),
        )
    )
    if current_user.role == "maintenance_team":
        team = current_user.maintenance_team
        if team is None:
            abort(404)
        latest_assignments = (
            db.session.query(
                db.func.max(Assignment.id).label("assignment_id"),
            )
            .group_by(Assignment.complaint_id)
            .subquery()
        )
        query = (
            query.join(Assignment)
            .join(
                latest_assignments,
                Assignment.id == latest_assignments.c.assignment_id,
            )
            .filter(Assignment.team_id == team.id)
        )
    return query


@maps.get("/map")
@role_required("citizen", "admin", "maintenance_team")
def map_page():
    return render_template(
        "maps/map.html",
        categories=Category.query.order_by(Category.name).all(),
        statuses=STATUS_LABELS,
        priorities=PRIORITIES,
        current_filters={
            "category": request.args.get("category", ""),
            "status": request.args.get("status", ""),
            "priority": request.args.get("priority", ""),
            "from_date": request.args.get("from_date", ""),
            "to_date": request.args.get("to_date", ""),
        },
    )


@maps.get("/api/complaints/map")
@role_required("citizen", "admin", "maintenance_team")
def map_data():
    category_filter = request.args.get("category", "").strip()
    status_filter = request.args.get("status", "").strip()
    priority_filter = request.args.get("priority", "").strip()
    from_date = _parse_filter_date("from_date")
    to_date = _parse_filter_date("to_date")

    if status_filter and status_filter not in COMPLAINT_STATUSES:
        abort(400, description="Choose a valid complaint status.")
    if priority_filter and priority_filter not in PRIORITIES:
        abort(400, description="Choose a valid complaint priority.")
    if from_date and to_date and from_date > to_date:
        abort(400, description="The start date must not be after the end date.")

    query = _map_complaint_query()
    if category_filter:
        try:
            category_id = int(category_filter)
        except ValueError:
            abort(400, description="Choose a valid complaint category.")
        if category_id < 1 or category_id > 2**63 - 1:
            abort(400, description="Choose a valid complaint category.")
        if db.session.get(Category, category_id) is None:
            abort(400, description="Choose a valid complaint category.")
        query = query.filter(Complaint.category_id == category_id)
    if status_filter:
        query = query.filter(Complaint.status == status_filter)
    if priority_filter:
        query = query.filter(Complaint.priority == priority_filter)
    if from_date:
        query = query.filter(
            Complaint.created_at >= datetime.combine(from_date, time.min)
        )
    if to_date:
        if to_date == date.max:
            query = query.filter(Complaint.created_at <= datetime.max)
        else:
            query = query.filter(
                Complaint.created_at
                < datetime.combine(to_date + timedelta(days=1), time.min)
            )

    complaints = query.order_by(
        Complaint.created_at.desc(),
        Complaint.id.desc(),
    ).all()
    items = [
        {
            "id": complaint.id,
            "public_id": complaint.public_id,
            "title": complaint.title,
            "category": complaint.category.name,
            "priority": complaint.priority,
            "status": complaint.status,
            "status_label": STATUS_LABELS.get(
                complaint.status,
                complaint.status.replace("_", " ").title(),
            ),
            "created_at": complaint.created_at.isoformat(),
            "latitude": complaint.latitude,
            "longitude": complaint.longitude,
            "details_url": _details_url(complaint),
        }
        for complaint in complaints
    ]
    response = jsonify(items=items, count=len(items))
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _details_url(complaint):
    if current_user.role == "admin":
        return url_for("admin.complaint_detail", complaint_id=complaint.id)
    if current_user.role == "maintenance_team":
        return url_for("maintenance.task_detail", complaint_id=complaint.id)
    if complaint.reporter_id == current_user.id:
        return url_for("reporting.complaint_detail", complaint_id=complaint.id)
    return None
