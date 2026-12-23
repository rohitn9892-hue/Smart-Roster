"""Saves what the engine decides: generate, edit, repair, publish, log."""
from datetime import date, timedelta

from .engine import snapshot
from .engine.checker import MUST, check, nice
from .engine.solver import diff, solve
from .models import ChangeLog, Cover, Roster, RosterDay, db, now


def log(roster, text):
    published = roster.status == "PUBLISHED"
    if published:
        roster.version += 1
    roster.proposal = None  # any change makes a waiting repair out of date
    db.session.add(ChangeLog(roster_id=roster.id, text=text, after_publish=published))


def save_plan(roster, snap, plan):
    """Replace the saved month with this plan, keeping manual locks."""
    RosterDay.query.filter_by(roster_id=roster.id).delete()
    Cover.query.filter_by(roster_id=roster.id).delete()
    db.session.add_all(RosterDay(roster_id=roster.id, employee_id=e, date=d, status=code, locked=(e, d) in snap.locked)
                       for (e, d), code in plan.status.items())
    db.session.add_all(Cover(roster_id=roster.id, brand_process_id=b, date=d, employee_id=e, locked=locked)
                       for (b, d), who in plan.covers.items() for e, locked in who.items())


def past_cutoff(year, month):
    """Days that already happened must not be rewritten."""
    t = date.today()
    return t if (t.year, t.month) == (year, month) else None


def generate(year, month, keep_edits=True):
    snap, roster = snapshot.load(year, month)
    if not snap.emps:
        raise ValueError("Add employees before generating a roster.")
    if not keep_edits:
        snap.locked.clear()
        snap.covers.clear()
    plan = solve(snap, frozen_before=past_cutoff(year, month))
    if not roster:
        roster = Roster(year=year, month=month)
        db.session.add(roster)
        db.session.flush()
    save_plan(roster, snap, plan)
    log(roster, f"Roster generated in {plan.seconds:g}s.")
    roster.status, roster.generated_at = "DRAFT", now()
    db.session.commit()
    return plan


def propose_repair(year, month):
    """Work out the smallest set of changes. Nothing is saved until the manager approves."""
    snap, roster = snapshot.load(year, month)
    before = sum(i.level == MUST for i in check(snap))
    plan = solve(snap, repair=True, frozen_before=past_cutoff(year, month))
    changes = diff(snap, plan)
    trial = snap.clone()
    trial.status, trial.covers = plan.status, plan.covers
    changes["before"], changes["after"] = before, sum(i.level == MUST for i in check(trial))
    roster.proposal = changes
    db.session.commit()
    return changes


def apply_proposal(year, month):
    snap, roster = snapshot.load(year, month)
    p = roster.proposal
    if not p:
        return False
    for c in p["days"]:
        set_status(roster, snap, c["emp"], date.fromisoformat(c["date"]), c["new"], False)
    for c in p["covers"]:
        d = date.fromisoformat(c["date"])
        key = dict(roster_id=roster.id, brand_process_id=c["bp"], date=d, employee_id=c["emp"])
        row = db.session.get(Cover, key)
        if c["add"] and not row:
            db.session.add(Cover(**key))
        elif not c["add"] and row:
            db.session.delete(row)
        db.session.flush()
    log(roster, f"Repair approved: {len(p['days'])} day changes, {len(p['covers'])} backup changes.")
    db.session.commit()
    return True


def set_status(roster, snap, emp_id, d, code, locked=True):
    """Change one day. Someone who stops working also drops their covers that day."""
    key = dict(roster_id=roster.id, employee_id=emp_id, date=d)
    row = db.session.get(RosterDay, key)
    if row is None:
        row = RosterDay(**key, status=code)
        db.session.add(row)
    row.status, row.locked = code, locked
    snap.status[emp_id, d] = code
    if code != "W":
        for c in Cover.query.filter_by(roster_id=roster.id, employee_id=emp_id, date=d):
            db.session.delete(c)
        for (b, day), who in snap.covers.items():
            if day == d:
                who.pop(emp_id, None)
    db.session.flush()


def month_rosters(start, end):
    """Saved rosters overlapping a date range."""
    return [r for r in Roster.query.order_by(Roster.year, Roster.month)
            if (start.year, start.month) <= (r.year, r.month) <= (end.year, end.month)]


def sync_leave(leave, added):
    """Reflect an approved (or cancelled) leave in rosters that already exist."""
    for roster in month_rosters(leave.start, leave.end):
        snap, _ = snapshot.load(roster.year, roster.month)
        for d in snap.days:
            if not leave.start <= d <= leave.end or leave.employee_id not in snap.emps:
                continue
            still = snap.leave.get((leave.employee_id, d))
            code = still or ("PH" if d in snap.holidays else "W")
            if added or snap.status.get((leave.employee_id, d)) in ("L", "CO"):
                set_status(roster, snap, leave.employee_id, d, code, False)
        word = "approved" if added else "cancelled"
        log(roster, f"Leave {word}: {leave.employee.name}, {nice(leave.start)} to {nice(leave.end)}.")


def holiday_credits(snap):
    """Holidays each person works this month: the comp-offs they earn."""
    return {e: sum(snap.works(e, d) for d in snap.holidays) for e in snap.emps}


def load_demo():
    from .seed import seed
    db.session.remove()  # an open read would block the table changes on PostgreSQL
    db.drop_all()
    db.create_all()
    seed()
    generate(2027, 1)


def add_months(first, n):
    for _ in range(abs(n)):
        first = (first + timedelta(days=32)).replace(day=1) if n > 0 else (first - timedelta(days=1)).replace(day=1)
    return first


