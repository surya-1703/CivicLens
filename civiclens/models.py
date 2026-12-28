from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


COMPLAINT_STATUSES = (
    "submitted",
    "under_review",
    "verified",
    "assigned",
    "accepted",
    "in_progress",
    "awaiting_admin_verification",
    "completed",
    "resolved",
    "rejected",
)


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('citizen', 'admin', 'maintenance_team')",
            name="check_user_role",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(30))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), nullable=False, default="citizen")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    complaints = db.relationship("Complaint", back_populates="reporter")
    assignments_made = db.relationship(
        "Assignment",
        back_populates="assigned_by",
        foreign_keys="Assignment.assigned_by_user_id",
    )
    status_changes = db.relationship("StatusHistory", back_populates="changed_by")
    task_updates_submitted = db.relationship(
        "TaskUpdate",
        back_populates="submitted_by",
        foreign_keys="TaskUpdate.submitted_by_user_id",
    )
    completion_reviews = db.relationship(
        "TaskUpdate",
        back_populates="reviewed_by",
        foreign_keys="TaskUpdate.reviewed_by_user_id",
    )
    maintenance_team = db.relationship(
        "MaintenanceTeam",
        back_populates="user",
        uselist=False,
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Category(db.Model):
    __tablename__ = "categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    complaints = db.relationship("Complaint", back_populates="category")
    maintenance_teams = db.relationship(
        "MaintenanceTeam",
        back_populates="specialization",
    )


class MaintenanceTeam(db.Model):
    __tablename__ = "maintenance_teams"
    __table_args__ = (
        db.Index("uq_maintenance_teams_user_id", "user_id", unique=True),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    email = db.Column(db.String(254), unique=True)
    phone = db.Column(db.String(30))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"))

    assignments = db.relationship("Assignment", back_populates="team")
    user = db.relationship("User", back_populates="maintenance_team")
    specialization = db.relationship(
        "Category",
        back_populates="maintenance_teams",
    )


class Complaint(db.Model):
    __tablename__ = "complaints"
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('submitted', 'under_review', 'verified', 'assigned', "
            "'accepted', 'in_progress', 'awaiting_admin_verification', "
            "'completed', 'resolved', 'rejected')",
            name="check_complaint_status",
        ),
        db.CheckConstraint(
            "priority IN ('low', 'medium', 'high', 'critical')",
            name="check_complaint_priority",
        ),
        db.Index(
            "uq_complaints_submission_key",
            "submission_key",
            unique=True,
        ),
        db.Index("ix_complaints_coordinates", "latitude", "longitude"),
        db.Index(
            "ix_complaints_map_filters",
            "category_id",
            "status",
            "priority",
            "created_at",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=False)
    address = db.Column(db.String(255), nullable=False)
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    image_filename = db.Column(db.String(80))
    submission_key = db.Column(db.String(64))
    status = db.Column(db.String(32), nullable=False, default="submitted", index=True)
    priority = db.Column(
        db.String(16),
        nullable=False,
        default="medium",
        server_default=db.text("'medium'"),
    )
    reporter_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    reporter = db.relationship("User", back_populates="complaints")
    category = db.relationship("Category", back_populates="complaints")
    assignments = db.relationship("Assignment", back_populates="complaint")
    status_history = db.relationship(
        "StatusHistory",
        back_populates="complaint",
        order_by="StatusHistory.created_at, StatusHistory.id",
    )

    @property
    def public_id(self):
        return f"CL-{self.id:06d}"


class Assignment(db.Model):
    __tablename__ = "assignments"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer, db.ForeignKey("complaints.id"), nullable=False, index=True
    )
    team_id = db.Column(
        db.Integer, db.ForeignKey("maintenance_teams.id"), nullable=False, index=True
    )
    assigned_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    notes = db.Column(db.Text)
    assigned_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    complaint = db.relationship("Complaint", back_populates="assignments")
    team = db.relationship("MaintenanceTeam", back_populates="assignments")
    task_updates = db.relationship(
        "TaskUpdate",
        back_populates="assignment",
        order_by="TaskUpdate.created_at, TaskUpdate.id",
    )
    assigned_by = db.relationship(
        "User",
        back_populates="assignments_made",
        foreign_keys=[assigned_by_user_id],
    )


class TaskUpdate(db.Model):
    __tablename__ = "task_updates"
    __table_args__ = (
        db.CheckConstraint(
            "update_type IN ('progress', 'completion_request')",
            name="check_task_update_type",
        ),
        db.CheckConstraint(
            "review_status IS NULL OR review_status IN "
            "('pending', 'approved', 'returned')",
            name="check_task_update_review_status",
        ),
        db.Index("ix_task_updates_public", "is_public", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    assignment_id = db.Column(
        db.Integer,
        db.ForeignKey("assignments.id"),
        nullable=False,
        index=True,
    )
    submitted_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
    )
    update_type = db.Column(db.String(32), nullable=False)
    notes = db.Column(db.Text, nullable=False)
    review_status = db.Column(db.String(16))
    review_note = db.Column(db.Text)
    is_public = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text("0"),
    )
    reviewed_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    assignment = db.relationship("Assignment", back_populates="task_updates")
    submitted_by = db.relationship(
        "User",
        back_populates="task_updates_submitted",
        foreign_keys=[submitted_by_user_id],
    )
    reviewed_by = db.relationship(
        "User",
        back_populates="completion_reviews",
        foreign_keys=[reviewed_by_user_id],
    )
    photos = db.relationship(
        "TaskUpdatePhoto",
        back_populates="task_update",
        cascade="all, delete-orphan",
        order_by="TaskUpdatePhoto.id",
    )


class TaskUpdatePhoto(db.Model):
    __tablename__ = "task_update_photos"

    id = db.Column(db.Integer, primary_key=True)
    task_update_id = db.Column(
        db.Integer,
        db.ForeignKey("task_updates.id"),
        nullable=False,
        index=True,
    )
    filename = db.Column(db.String(80), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    task_update = db.relationship("TaskUpdate", back_populates="photos")


class StatusHistory(db.Model):
    __tablename__ = "status_history"
    __table_args__ = (
        db.CheckConstraint(
            "previous_status IS NULL OR previous_status IN "
            "('submitted', 'under_review', 'verified', 'assigned', 'accepted', "
            "'in_progress', 'awaiting_admin_verification', 'completed', 'resolved', "
            "'rejected')",
            name="check_previous_complaint_status",
        ),
        db.CheckConstraint(
            "new_status IN "
            "('submitted', 'under_review', 'verified', 'assigned', 'accepted', "
            "'in_progress', 'awaiting_admin_verification', 'completed', 'resolved', "
            "'rejected')",
            name="check_new_complaint_status",
        ),
        db.Index(
            "ix_status_history_complaint_created",
            "complaint_id",
            "created_at",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer, db.ForeignKey("complaints.id"), nullable=False, index=True
    )
    previous_status = db.Column(db.String(32))
    new_status = db.Column(db.String(32), nullable=False)
    note = db.Column(db.Text)
    is_public = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text("0"),
    )
    changed_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    complaint = db.relationship("Complaint", back_populates="status_history")
    changed_by = db.relationship("User", back_populates="status_changes")
