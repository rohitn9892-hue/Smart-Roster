"""Setup pages: employees, brands, processes, pods, holidays. No code changes needed."""
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from .models import (CALENDARS, SHIFTS, Assignment, Brand, BrandProcess, Employee, Holiday, Leave, Pod,
                     Process, SpecialDay, db)

bp = Blueprint("setup", __name__, url_prefix="/setup")
ROLES = ["Executive", "Reliever", "Pod Lead"]


class Bad(ValueError):
    pass


@bp.errorhandler(Bad)
def bad(e):
    db.session.rollback()
    flash(str(e), "bad")
    return redirect(request.referrer or url_for("setup.employees"))


def text(name, label, size=80):
    v = request.form.get(name, "").strip()
    if not v:
        raise Bad(f"{label} is required.")
    return v[:size]


def number(name, label, low, high, kind=int):
    try:
        v = kind(request.form.get(name, ""))
    except ValueError:
        raise Bad(f"{label} must be a number.") from None
    if not low <= v <= high:
        raise Bad(f"{label} must be between {low} and {high}.")
    return v


def choice(name, allowed):
    v = request.form.get(name)
    if v not in allowed:
        raise Bad("Pick a valid option.")
    return v


def pod_id():
    v = request.form.get("pod_id", type=int)
    return v if v and db.session.get(Pod, v) else None


def save(message, to, **kw):
    try:
        db.session.commit()
    except IntegrityError:
        raise Bad("That already exists. Use a different name or date.") from None
    flash(message, "good")
    return redirect(url_for(to, **kw))


# ---- employees -------------------------------------------------------------------
@bp.get("/")
@bp.get("/employees")
def employees():
    work = {}
    for a in Assignment.query:
        work.setdefault(a.employee_id, {}).setdefault(a.brand_process.brand.name, []).append(a.brand_process.process.code)
    return render_template("setup_employees.html", tab="employees", work=work,
                           people=Employee.query.order_by(Employee.active.desc(), Employee.name).all())


@bp.route("/employees/<int:emp_id>", methods=["GET", "POST"])
@bp.route("/employees/new", methods=["GET", "POST"])
def employee(emp_id=None):
    e = db.get_or_404(Employee, emp_id) if emp_id else Employee(
        name="", role="Executive", shift="DAY", capacity_hours=8, offs_per_week=1, off_day=6)
    if request.method == "POST":
        with db.session.no_autoflush:
            e.name, e.pod_id = text("name", "Name"), pod_id()
            e.role, e.shift = choice("role", ROLES), choice("shift", SHIFTS)
            e.capacity_hours = number("capacity_hours", "Daily hours", 1, 12, float)
            e.offs_per_week = number("offs_per_week", "Offs per week", 1, 3)
            e.off_day = number("off_day", "Off day", 0, 6)
            e.off_fixed = choice("off_kind", ["fixed", "preferred"]) == "fixed"
            e.can_backup, e.active = "can_backup" in request.form, "active" in request.form
            ids = request.form.getlist("skills", type=int)
            e.skills = Process.query.filter(Process.id.in_(ids)).all()
            db.session.add(e)
        return save(f"{e.name} saved. Conflicts are rechecked with the new details.", "setup.employees")
    return render_template("setup_employee.html", tab="employees", e=e, roles=ROLES,
                           pods=Pod.query.order_by(Pod.name).all(), processes=Process.query.order_by(Process.id).all())


@bp.post("/employees/<int:emp_id>/delete")
def employee_delete(emp_id):
    from .models import Cover, RosterDay
    e = db.get_or_404(Employee, emp_id)
    for pod in Pod.query.filter_by(lead_id=e.id):
        pod.lead_id = None
    for model in (Assignment, Leave, RosterDay, Cover):
        model.query.filter_by(employee_id=e.id).delete()
    e.skills = []
    db.session.flush()
    db.session.delete(e)
    return save(f"{e.name} removed.", "setup.employees")


# ---- brands and assignments ------------------------------------------------------
@bp.route("/brands", methods=["GET", "POST"])
def brands():
    if request.method == "POST":
        b = Brand(name=text("name", "Brand name"), pod_id=pod_id())
        db.session.add(b)
        try:
            db.session.flush()
        except IntegrityError:
            raise Bad("A brand with that name exists.") from None
        return save("Brand added. Now add its processes.", "setup.brand", brand_id=b.id)
    return render_template("setup_brands.html", tab="brands", brands=Brand.query.order_by(Brand.name).all(),
                           pods=Pod.query.order_by(Pod.name).all())


@bp.route("/brands/<int:brand_id>", methods=["GET", "POST"])
def brand(brand_id):
    b = db.get_or_404(Brand, brand_id)
    if request.method == "POST":
        b.name, b.pod_id, b.active = text("name", "Brand name"), pod_id(), "active" in request.form
        return save("Brand saved.", "setup.brand", brand_id=b.id)
    used = {x.process_id for x in b.processes}
    return render_template(
        "setup_brand.html", tab="brands", b=b, pods=Pod.query.order_by(Pod.name).all(),
        free=[p for p in Process.query.order_by(Process.id) if p.id not in used],
        people=Employee.query.filter_by(active=True).order_by(Employee.name).all(),
        special=SpecialDay.query.join(BrandProcess).filter(BrandProcess.brand_id == b.id).order_by(SpecialDay.date).all())


@bp.post("/brands/<int:brand_id>/delete")
def brand_delete(brand_id):
    b = db.get_or_404(Brand, brand_id)
    for x in b.processes:
        clear_process(x.id)
    db.session.delete(b)
    return save("Brand removed.", "setup.brands")


def clear_process(bp_id):
    from .models import Cover
    Cover.query.filter_by(brand_process_id=bp_id).delete()
    SpecialDay.query.filter_by(brand_process_id=bp_id).delete()


def read_rules(x):
    x.calendar, x.shift = choice("calendar", CALENDARS), choice("shift", SHIFTS)
    x.hours = number("hours", "Hours", 0.5, 12, float)
    x.min_staff = number("min_staff", "Minimum staff", 0, 20)
    x.min_by_weekday = {str(i): number(f"min_{i}", "Weekday minimum", 0, 20)
                        for i in range(7) if request.form.get(f"min_{i}", "").strip()}


@bp.post("/brands/<int:brand_id>/process")
def process_add(brand_id):
    b = db.get_or_404(Brand, brand_id)
    p = db.session.get(Process, request.form.get("process_id", type=int) or 0)
    if not p:
        raise Bad("Pick a process.")
    x = BrandProcess(brand_id=b.id, process_id=p.id)
    read_rules(x)
    db.session.add(x)
    return save(f"{p.name} added. Assign someone to it.", "setup.brand", brand_id=b.id)


@bp.post("/process/<int:bp_id>/<action>")
def process_edit(bp_id, action):
    x = db.get_or_404(BrandProcess, bp_id)
    brand_id = x.brand_id
    if action == "rules":
        read_rules(x)
        message = "Rules saved. If a roster exists, check Conflicts for new gaps."
    elif action == "assign":
        e = db.session.get(Employee, request.form.get("employee_id", type=int) or 0)
        if not e:
            raise Bad("Pick an employee.")
        db.session.add(Assignment(employee_id=e.id, brand_process_id=x.id))
        message = f"{e.name} assigned."
    elif action == "unassign":
        Assignment.query.filter_by(brand_process_id=x.id, employee_id=request.form.get("employee_id", type=int)).delete()
        message = "Assignment removed."
    elif action == "special":
        try:
            d = date.fromisoformat(request.form.get("date", ""))
        except ValueError:
            raise Bad("Enter a date.") from None
        db.session.add(SpecialDay(brand_process_id=x.id, date=d, min_staff=number("min_staff", "People", 0, 20),
                                  note=request.form.get("note", "")[:120]))
        message = "Special day added."
    elif action == "delete":
        clear_process(x.id)
        db.session.delete(x)
        message = "Process removed from this brand."
    else:
        abort(404)
    return save(message, "setup.brand", brand_id=brand_id)


@bp.post("/special/<int:sid>/delete")
def special_delete(sid):
    s = db.get_or_404(SpecialDay, sid)
    brand_id = s.brand_process.brand_id
    db.session.delete(s)
    return save("Special day removed.", "setup.brand", brand_id=brand_id)


# ---- pods, processes, holidays -----------------------------------------------------
@bp.get("/other")
def other():
    return render_template("setup_other.html", tab="other", pods=Pod.query.order_by(Pod.name).all(),
                           processes=Process.query.order_by(Process.id).all(),
                           holidays=Holiday.query.order_by(Holiday.date).all(),
                           people=Employee.query.filter_by(active=True).order_by(Employee.name).all())


@bp.post("/pods")
def pod_save():
    i = request.form.get("id", type=int)
    p = db.get_or_404(Pod, i) if i else Pod()
    with db.session.no_autoflush:
        p.name = text("name", "Pod name")
        lead = request.form.get("lead_id", type=int)
        p.lead_id = lead if lead and db.session.get(Employee, lead) else None
        db.session.add(p)
    return save("Pod saved.", "setup.other")


@bp.post("/pods/<int:i>/delete")
def pod_delete(i):
    p = db.get_or_404(Pod, i)
    if Employee.query.filter_by(pod_id=i).first() or Brand.query.filter_by(pod_id=i).first():
        raise Bad("Move this pod's employees and brands first.")
    db.session.delete(p)
    return save("Pod removed.", "setup.other")


@bp.post("/processes")
def process_new():
    db.session.add(Process(code=text("code", "Short code", 12).upper(), name=text("name", "Name")))
    return save("Process added. Give it to employees as a skill, then add it to brands.", "setup.other")


@bp.post("/processes/<int:i>/delete")
def process_delete(i):
    p = db.get_or_404(Process, i)
    if BrandProcess.query.filter_by(process_id=i).first():
        raise Bad("Brands still use this process. Remove it from them first.")
    for e in Employee.query.filter(Employee.skills.any(Process.id == i)):
        e.skills.remove(p)
    db.session.flush()
    db.session.delete(p)
    return save("Process removed.", "setup.other")


@bp.post("/holidays")
def holiday_new():
    try:
        d = date.fromisoformat(request.form.get("date", ""))
    except ValueError:
        raise Bad("Enter a date.") from None
    db.session.add(Holiday(date=d, name=text("name", "Name")))
    return save("Holiday added. If that month has a roster, regenerate it or run a repair.", "setup.other")


@bp.post("/holidays/<int:i>/delete")
def holiday_delete(i):
    db.session.delete(db.get_or_404(Holiday, i))
    return save("Holiday removed. Regenerate that month if it has a roster.", "setup.other")
