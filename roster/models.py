"""Database tables.

The key idea: a *brand process* (e.g. "GlowSkin / Customer Support") is the thing
that needs coverage. It owns the operating calendar and the minimum staffing.
Employees own their weekly off, shift, skills and daily hours. Keeping the two
apart is what lets a brand run 365 days while each person still gets a day off.
"""
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

CALENDARS = {
    "ALL_DAYS": "365 days",
    "NO_HOLIDAYS": "Daily, public holidays off",
    "NO_SUN_HOLIDAYS": "Sundays and public holidays off",
}
SHIFTS = {"DAY": "Day (10:00-19:00)", "EVENING": "Evening (14:00-23:00)"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
LEAVE_KINDS = {"LEAVE": "Planned leave", "COMP_OFF": "Comp-off", "UNAVAILABLE": "Unavailable"}

# Codes used in the roster grid
STATUS = {
    "W": "Working",
    "WO": "Weekly off",
    "PH": "Public holiday off",
    "L": "Leave",
    "CO": "Comp-off",
}


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


employee_skill = db.Table(
    "employee_skill",
    db.Column("employee_id", db.ForeignKey("employee.id", ondelete="CASCADE"), primary_key=True),
    db.Column("process_id", db.ForeignKey("process.id", ondelete="CASCADE"), primary_key=True),
)


class Pod(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    lead_id = db.Column(
        db.ForeignKey("employee.id", use_alter=True, name="fk_pod_lead", ondelete="SET NULL")
    )
    lead = db.relationship("Employee", foreign_keys=[lead_id], post_update=True)


class Process(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(12), nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False)


class Employee(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    pod_id = db.Column(db.ForeignKey("pod.id", ondelete="SET NULL"))
    role = db.Column(db.String(20), nullable=False, default="Executive")  # Executive / Reliever / Pod Lead
    shift = db.Column(db.String(10), nullable=False, default="DAY")
    capacity_hours = db.Column(db.Float, nullable=False, default=8)
    offs_per_week = db.Column(db.Integer, nullable=False, default=1)
    off_day = db.Column(db.Integer, nullable=False, default=6)  # 0 = Monday
    off_fixed = db.Column(db.Boolean, nullable=False, default=False)  # fixed = mandatory, else preference
    can_backup = db.Column(db.Boolean, nullable=False, default=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    pod = db.relationship("Pod", foreign_keys=[pod_id])
    skills = db.relationship("Process", secondary=employee_skill)


class Brand(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    pod_id = db.Column(db.ForeignKey("pod.id", ondelete="SET NULL"))
    active = db.Column(db.Boolean, nullable=False, default=True)
    pod = db.relationship("Pod")
    processes = db.relationship("BrandProcess", back_populates="brand", cascade="all, delete-orphan")


class BrandProcess(db.Model):
    """One process run for one brand: the unit that must be covered."""
    id = db.Column(db.Integer, primary_key=True)
    brand_id = db.Column(db.ForeignKey("brand.id", ondelete="CASCADE"), nullable=False)
    process_id = db.Column(db.ForeignKey("process.id", ondelete="CASCADE"), nullable=False)
    calendar = db.Column(db.String(20), nullable=False, default="ALL_DAYS")
    shift = db.Column(db.String(10), nullable=False, default="DAY")
    hours = db.Column(db.Float, nullable=False, default=2)  # per person per day
    min_staff = db.Column(db.Integer, nullable=False, default=1)
    min_by_weekday = db.Column(db.JSON, nullable=False, default=dict)  # {"6": 2} = 2 people on Sundays
    brand = db.relationship("Brand", back_populates="processes")
    process = db.relationship("Process")
    assignments = db.relationship("Assignment", back_populates="brand_process", cascade="all, delete-orphan")
    __table_args__ = (db.UniqueConstraint("brand_id", "process_id"),)


class Assignment(db.Model):
    """This employee normally handles this brand process."""
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False)
    brand_process_id = db.Column(db.ForeignKey("brand_process.id", ondelete="CASCADE"), nullable=False)
    employee = db.relationship("Employee")
    brand_process = db.relationship("BrandProcess", back_populates="assignments")
    __table_args__ = (db.UniqueConstraint("employee_id", "brand_process_id"),)


class SpecialDay(db.Model):
    """Overrides the staffing need of a brand process on one date (sale day, closure)."""
    id = db.Column(db.Integer, primary_key=True)
    brand_process_id = db.Column(db.ForeignKey("brand_process.id", ondelete="CASCADE"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    min_staff = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(120), default="")
    brand_process = db.relationship("BrandProcess")
    __table_args__ = (db.UniqueConstraint("brand_process_id", "date"),)


class Holiday(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False)


class Leave(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False)
    start = db.Column(db.Date, nullable=False)
    end = db.Column(db.Date, nullable=False)
    kind = db.Column(db.String(12), nullable=False, default="LEAVE")
    status = db.Column(db.String(10), nullable=False, default="PENDING")  # PENDING / APPROVED / REJECTED
    note = db.Column(db.String(160), default="")
    employee = db.relationship("Employee")


class Roster(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(10), nullable=False, default="DRAFT")  # DRAFT / PUBLISHED
    version = db.Column(db.Integer, nullable=False, default=1)
    publish_note = db.Column(db.String(300), default="")
    generated_at = db.Column(db.DateTime, default=now)
    published_at = db.Column(db.DateTime)
    proposal = db.Column(db.JSON)  # repair waiting for the manager's approval
    __table_args__ = (db.UniqueConstraint("year", "month"),)


class RosterDay(db.Model):
    roster_id = db.Column(db.ForeignKey("roster.id", ondelete="CASCADE"), primary_key=True)
    employee_id = db.Column(db.ForeignKey("employee.id", ondelete="CASCADE"), primary_key=True)
    date = db.Column(db.Date, primary_key=True)
    status = db.Column(db.String(2), nullable=False)
    locked = db.Column(db.Boolean, nullable=False, default=False)  # manual edit, scheduler must keep it


class Cover(db.Model):
    """A backup standing in on a brand process for one day."""
    roster_id = db.Column(db.ForeignKey("roster.id", ondelete="CASCADE"), primary_key=True)
    brand_process_id = db.Column(db.ForeignKey("brand_process.id", ondelete="CASCADE"), primary_key=True)
    date = db.Column(db.Date, primary_key=True)
    employee_id = db.Column(db.ForeignKey("employee.id", ondelete="CASCADE"), primary_key=True)
    locked = db.Column(db.Boolean, nullable=False, default=False)


class ChangeLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    roster_id = db.Column(db.ForeignKey("roster.id", ondelete="CASCADE"), nullable=False)
    at = db.Column(db.DateTime, default=now)
    text = db.Column(db.Text, nullable=False)
    after_publish = db.Column(db.Boolean, nullable=False, default=False)
