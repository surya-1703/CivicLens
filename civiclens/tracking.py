STATUS_EVENT_LABELS = {
    "submitted": "Complaint submitted",
    "under_review": "Complaint reviewed",
    "verified": "Complaint verified",
    "assigned": "Maintenance team assigned",
    "accepted": "Task accepted",
    "awaiting_admin_verification": "Completion submitted for admin verification",
    "completed": "Work completed",
    "resolved": "Complaint resolved",
    "rejected": "Complaint rejected",
    "cancelled": "Complaint cancelled",
}


def build_complaint_timeline(
    complaint,
    include_private=False,
    assignment=None,
    since=None,
):
    events = []
    for history in complaint.status_history:
        if since and history.created_at < since:
            continue
        label = _status_event_label(history.previous_status, history.new_status)
        events.append(
            {
                "occurred_at": history.created_at,
                "order": 3 if history.new_status == "resolved" else 0,
                "label": label,
                "note": (
                    history.note
                    if include_private or history.is_public
                    else None
                ),
                "actor": (
                    history.changed_by.full_name
                    if include_private and history.changed_by
                    else None
                ),
                "photos": (),
            }
        )

    assignments = [assignment] if assignment is not None else complaint.assignments
    for assignment_record in assignments:
        for update in assignment_record.task_updates:
            is_visible = include_private or update.is_public
            if is_visible:
                events.append(
                    {
                        "occurred_at": update.created_at,
                        "order": 1,
                        "label": (
                            "Completion submitted"
                            if update.update_type == "completion_request"
                            else "Progress update"
                        ),
                        "note": update.notes,
                        "actor": (
                            update.submitted_by.full_name
                            if include_private and update.submitted_by
                            else None
                        ),
                        "photos": tuple(update.photos),
                    }
                )

            if not update.reviewed_at or update.review_status not in {
                "approved",
                "returned",
            }:
                continue
            review_visible = include_private or (
                update.review_status == "approved" and update.is_public
            )
            if not review_visible:
                continue
            events.append(
                {
                    "occurred_at": update.reviewed_at,
                    "order": 2,
                    "label": (
                        "Completion verified by an administrator"
                        if update.review_status == "approved"
                        else "Returned for further work"
                    ),
                    "note": update.review_note,
                    "actor": (
                        update.reviewed_by.full_name
                        if include_private and update.reviewed_by
                        else None
                    ),
                    "photos": (),
                }
            )

    events.sort(key=lambda event: (event["occurred_at"], event["order"]))
    return events


def _status_event_label(previous_status, new_status):
    if new_status == "in_progress" and previous_status == "awaiting_admin_verification":
        return "Additional work requested"
    return STATUS_EVENT_LABELS.get(
        new_status,
        new_status.replace("_", " ").title(),
    )
