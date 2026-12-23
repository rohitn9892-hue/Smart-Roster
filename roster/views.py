"""Pages for planning: overview, roster views, conflicts, changes, publishing."""
import csv
import io
import secrets
from datetime import date

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request,
                   session, url_for)

from . import service
from .engine import snapshot
from .engine.checker import MUST, check, coverage_percent, leave_impact, nice
from .engine.suggest import apply_option, suggest, why_no_backup
from .models import ChangeLog, Cover, Employee, Leave, Pod, Process, Roster, RosterDay, db, now

bp = Blueprint("main", __name__)


def month():
    """Month being viewed: ?m=2027-01, else the last one viewed, else the newest roster."""
    raw = request.values.get("m") or session.get("m")
    try:
        first = date.fromisoformat(f"{raw}-01")
    except ValueError:
        r = Roster.query.order_by(Roster.year.desc(), Roster.month.desc()).first()
        first = date(r.year, r.month, 1) if r else service.add_months(date.today().replace(day=1), 1)
    session["m"] = f"{first:%Y-%m}"
    return first


def page(template, first, snap, roster, **kw):
    return render_template(template, first=first, snap=snap, roster=roster, m=f"{first:%Y-%m}",
                           prev_m=f"{service.add_months(first, -1):%Y-%m}",
                           next_m=f"{service.add_months(first, 1):%Y-%m}", **kw)


def need_roster():
    first = month()
    snap, roster = snapshot.load(first.year, first.month)
    if not roster:
        abort(404, "Generate this month's roster first.")
    return first, snap, roster


def back():
    """Return to the page the form was on (own pages only)."""
    to = request.form.get("next", "")
    return redirect(to if to.startswith("/") and not to.startswith(("//", "/\\")) else url_for("main.overview"))


def gap_note(before, snap):
    """One sentence that says what an edit did to coverage."""
    after = snap.gaps()
    new = {k for k in after if after[k] > before.get(k, 0)}
    fixed = {k for k in before if before[k] > after.get(k, 0)}
    if new:
        names = sorted({f"{snap.bps[b].brand} on {nice(d)}" for b, d in new})
        return f"Saved, but it creates a coverage gap: {', '.join(names)}.", "bad"
    if fixed:
        names = sorted({f"{snap.bps[b].brand} on {nice(d)}" for b, d in fixed})
        return f"Saved. Coverage fixed: {', '.join(names)}.", "good"
    return "Saved. Coverage is unchanged.", "good"


# ---- sign in ---------------------------------------------------------------------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        cfg = current_app.config
        ok = (secrets.compare_digest(request.form.get("username", "").encode(), cfg["APP_USERNAME"].encode())
              and secrets.compare_digest(request.form.get("password", "").encode(), cfg["APP_PASSWORD"].encode()))
        if ok:
            session["user"] = cfg["APP_USERNAME"]
            return redirect(url_for("main.overview"))
        flash("Wrong username or password.", "bad")
    return render_template("login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.get("/health")
def health():
    return "ok"


# ---- overview --------------------------------------------------------------------
@bp.get("/")
def overview():
    first = month()
    snap, roster = snapshot.load(first.year, first.month)
    issues = check(snap, with_options=bool(roster))
    must = [i for i in issues if i.level == MUST]
    prefs = [i for i in issues if i.level != MUST]
    days = [dict(day=d, off=sum(snap.status.get((e, d)) != "W" for e in snap.emps),
                 work=sum(snap.works(e, d) for e in snap.emps),
                 gaps=len({snap.bps[b].brand for b, day in snap.gaps([d])})) for d in snap.days] if roster else []
    pending = Leave.query.filter_by(status="PENDING").count()
    brands = {b.brand_id for b in snap.bps.values()}
    solo = sum(len({e for b, x in snap.bps.items() if x.brand_id == br for e in snap.assigned[b]}) == 1 for br in brands)
    logs = ChangeLog.query.filter_by(roster_id=roster.id).order_by(ChangeLog.id.desc()).limit(6).all() if roster else []
    edits = len(snap.locked) + sum(v for who in snap.covers.values() for v in who.values())
    return page("overview.html", first, snap, roster, must=must, prefs=prefs, days=days, pending=pending,
                coverage=coverage_percent(snap) if roster else 0, brands=len(brands), solo=solo, logs=logs, edits=edits)


@bp.post("/generate")
def generate():
    first = month()
    try:
        plan = service.generate(first.year, first.month, "keep" in request.form)
        flash(f"Roster ready in {plan.seconds:g} seconds.", "good")
    except (RuntimeError, ValueError) as e:
        db.session.rollback()
        flash(str(e), "bad")
    return redirect(url_for("main.overview"))


@bp.post("/publish")
def publish():
    first, snap, roster = need_roster()
    open_issues = [i for i in check(snap) if i.level == MUST]
    note = request.form.get("note", "").strip()
    if open_issues and not note:
        flash(f"{len(open_issues)} mandatory issues are open. Fix them, or write why you accept them.", "bad")
        return redirect(url_for("main.overview"))
    service.log(roster, f"Published with {len(open_issues)} open issues. {note}".strip())
    roster.status, roster.published_at, roster.publish_note = "PUBLISHED", now(), note[:300]
    db.session.commit()
    flash("Roster published. Later edits are logged as changes to a published roster.", "good")
    return redirect(url_for("main.overview"))


@bp.post("/unpublish")
def unpublish():
    _, _, roster = need_roster()
    roster.status = "DRAFT"
    service.log(roster, "Moved back to draft.")
    db.session.commit()
    return redirect(url_for("main.overview"))


# ---- roster views ----------------------------------------------------------------
@bp.get("/roster")
def roster_view():
    first = month()
    snap, roster = snapshot.load(first.year, first.month)
    view = request.args.get("view", "company")
    if view not in ("company", "pod", "brand", "process", "employee"):
        abort(404)
    pick = request.args.get("id", type=int)
    pods = Pod.query.order_by(Pod.name).all()
    options, groups = [], []
    if view in ("company", "pod"):
        options = [(p.id, p.name) for p in pods] if view == "pod" else []
        for p in pods:
            people = [e for e in snap.emps.values() if e.pod_id == p.id]
            if people and (view == "company" or not pick or pick == p.id):
                people.sort(key=lambda e: ({"Pod Lead": 0, "Executive": 1}.get(e.role, 2), e.name))
                groups.append((f"{p.name} · Lead: {p.lead.name if p.lead else 'none'}", people))
        loose = [e for e in snap.emps.values() if e.pod_id is None]
        if loose and not pick:
            groups.append(("No pod", loose))
    elif view in ("brand", "process"):
        attr = "brand" if view == "brand" else "process"
        full = {p.code: p.name for p in Process.query}
        names = {}
        for b in snap.bps.values():
            names[getattr(b, attr + "_id")] = getattr(b, attr)
        options = sorted(((i, full.get(n, n)) for i, n in names.items()), key=lambda x: x[1])
        for i, label in options:
            rows = [b for b in snap.bps.values() if getattr(b, attr + "_id") == i]
            if not pick or pick == i:
                groups.append((label, rows))
    else:
        options = sorted(((e.id, e.name) for e in snap.emps.values()), key=lambda x: x[1])
        if pick not in snap.emps and options:
            pick = options[0][0]
    extra = {}
    if view == "employee" and pick in snap.emps:
        codes = [snap.status.get((pick, d)) for d in snap.days]
        extra = dict(emp=snap.emps[pick], counts={c: codes.count(c) for c in ("W", "WO", "PH", "L", "CO")},
                     credits=service.holiday_credits(snap)[pick],
                     own=[snap.bps[b] for b in snap.emp_bps[pick]],
                     cover_on={d: [snap.bps[b].label for (b, x), who in snap.covers.items() if x == d and pick in who]
                               for d in snap.days})
    flagged = {(i.emp_id, i.day) for i in check(snap) if i.level == MUST and i.emp_id} if roster else set()
    return page("roster.html", first, snap, roster, view=view, pick=pick, options=options, groups=groups,
                flagged=flagged, gap_days={d for _, d in snap.gaps()} if roster else set(), **extra)


@bp.get("/roster/day")
def day_dialog():
    """Contents of the edit window for one employee and day."""
    first, snap, roster = need_roster()
    e, d = request.args.get("e", type=int), parse_day(snap)
    if e not in snap.emps:
        abort(404)
    row = db.session.get(RosterDay, dict(roster_id=roster.id, employee_id=e, date=d))
    covering = [snap.bps[b] for (b, x), who in snap.covers.items() if x == d and e in who]
    own = [snap.bps[b] for b in snap.emp_bps[e] if snap.need(b, d)]
    _, impact = leave_impact(snap, e, d, d)
    return render_template("_day.html", snap=snap, emp=snap.emps[e], d=d, row=row, covering=covering, own=own,
                           on_leave=snap.leave.get((e, d)),
                           impact=sorted({snap.bps[b].brand for b, _ in impact}), back=request.args.get("next", ""))


@bp.get("/roster/cover")
def cover_dialog():
    """Contents of the edit window for one brand process and day."""
    first, snap, roster = need_roster()
    b, d = request.args.get("b", type=int), parse_day(snap)
    if b not in snap.bps:
        abort(404)
    options = suggest(snap, [b], d, limit=6) if snap.need(b, d) else []
    return render_template("_cover.html", snap=snap, b=snap.bps[b], d=d, need=snap.need(b, d),
                           duty=[snap.emps[e] for e in snap.on_duty(b, d)], covers=snap.covers.get((b, d), {}),
                           away=[snap.emps[e] for e in snap.assigned[b] if not snap.works(e, d)], options=options,
                           why=why_no_backup(snap, [b], d) if snap.shortage(b, d) and not options else "",
                           back=request.args.get("next", ""))


def parse_day(snap):
    try:
        d = date.fromisoformat(request.values.get("d", ""))
    except ValueError:
        abort(404)
    if d not in snap.days:
        abort(404)
    return d


@bp.post("/roster/day")
def edit_day():
    first, snap, roster = need_roster()
    e, d, code = request.form.get("e", type=int), parse_day(snap), request.form.get("status")
    if e not in snap.emps:
        abort(404)
    if request.form.get("unlock"):
        row = db.session.get(RosterDay, dict(roster_id=roster.id, employee_id=e, date=d))
        if row:
            row.locked = False
            db.session.commit()
        flash("Unlocked. The scheduler may change this day again.", "good")
        return back()
    if (e, d) in snap.leave:
        flash("This day is approved leave. Cancel the leave on the Changes page to edit it.", "bad")
        return back()
    if code not in ("W", "WO", "PH") or (code == "PH" and d not in snap.holidays):
        abort(400, "Pick a valid status.")
    before = snap.gaps()
    old = snap.status.get((e, d))
    service.set_status(roster, snap, e, d, code)
    service.log(roster, f"Edited: {snap.emps[e].name}, {nice(d)}, {old or 'empty'} to {code}.")
    db.session.commit()
    flash(*gap_note(before, snap))
    return back()


@bp.post("/roster/fix")
def apply_fix():
    """Assign a backup (and move their weekly off if the suggestion says so)."""
    first, snap, roster = need_roster()
    d, e = parse_day(snap), request.form.get("e", type=int)
    try:
        bps = [int(x) for x in request.form.get("bps", "").split(",")]
        swap = date.fromisoformat(request.form["swap"]) if request.form.get("swap") else None
    except ValueError:
        abort(400)
    if e not in snap.emps or any(b not in snap.bps for b in bps) or (swap and swap not in snap.days):
        abort(404)
    # The roster may have changed since the page was opened, so check the fix is still valid
    if not any(o["emp"] == e and o["swap_to"] == (swap.isoformat() if swap else None)
               for o in suggest(snap, bps, d, limit=99) if set(bps) <= set(o["bps"])):
        flash("That suggestion no longer fits, because the roster has changed. Here are fresh ones.", "bad")
        return back()
    before = snap.gaps()
    if swap:
        service.set_status(roster, snap, e, swap, "WO")
    if not snap.works(e, d):
        service.set_status(roster, snap, e, d, "W")
    apply_option(snap, e, bps, d)
    for b in bps:
        key = dict(roster_id=roster.id, brand_process_id=b, date=d, employee_id=e)
        if e not in snap.assigned[b] and not db.session.get(Cover, key):
            db.session.add(Cover(**key, locked=True))
    moved = f" Weekly off moved to {nice(swap)}." if swap else ""
    service.log(roster, f"Backup: {snap.emps[e].name} covers {', '.join(snap.bps[b].label for b in bps)} "
                        f"on {nice(d)}.{moved}")
    db.session.commit()
    flash(*gap_note(before, snap))
    return back()


@bp.post("/roster/uncover")
def remove_cover():
    first, snap, roster = need_roster()
    d, e, b = parse_day(snap), request.form.get("e", type=int), request.form.get("b", type=int)
    row = db.session.get(Cover, dict(roster_id=roster.id, brand_process_id=b, date=d, employee_id=e))
    if row:
        before = snap.gaps()
        db.session.delete(row)
        snap.covers[b, d].pop(e, None)
        service.log(roster, f"Backup removed: {snap.emps[e].name}, {snap.bps[b].label}, {nice(d)}.")
        db.session.commit()
        flash(*gap_note(before, snap))
    return back()


# ---- conflicts -------------------------------------------------------------------
@bp.get("/conflicts")
def conflicts():
    first = month()
    snap, roster = snapshot.load(first.year, first.month)
    issues = check(snap, with_options=True)
    proposal = None
    if roster and roster.proposal:
        p = roster.proposal
        name = lambda e: snap.emps[e].name if e in snap.emps else "Former employee"
        days = [(date.fromisoformat(c["date"]), name(c["emp"]), c["old"], c["new"]) for c in p["days"]]
        grouped = {}
        for c in p["covers"]:
            if c["bp"] in snap.bps:
                key = (c["date"], c["emp"], snap.bps[c["bp"]].brand, c["add"])
                grouped.setdefault(key, []).append(snap.bps[c["bp"]].process)
        covers = [(date.fromisoformat(d), name(e), brand, ", ".join(v), add) for (d, e, brand, add), v in grouped.items()]
        proposal = dict(days=days, covers=covers, before=p["before"], after=p["after"])
    return page("conflicts.html", first, snap, roster, must=[i for i in issues if i.level == MUST],
                prefs=[i for i in issues if i.level != MUST], proposal=proposal)


@bp.post("/repair")
def repair():
    first, snap, roster = need_roster()
    try:
        service.propose_repair(first.year, first.month)
    except RuntimeError as e:
        db.session.rollback()
        flash(str(e), "bad")
    return redirect(url_for("main.conflicts") + "#proposal")


@bp.post("/repair/apply")
def repair_apply():
    first = month()
    done = service.apply_proposal(first.year, first.month) if Roster.query.filter_by(
        year=first.year, month=first.month).first() else False
    flash("Repair applied." if done else "The roster changed since this repair was made. Run it again.",
          "good" if done else "bad")
    return redirect(url_for("main.conflicts"))


@bp.post("/repair/discard")
def repair_discard():
    _, _, roster = need_roster()
    roster.proposal = None
    db.session.commit()
    return redirect(url_for("main.conflicts"))


# ---- leave and other changes --------------------------------------------------------
@bp.get("/changes")
def changes():
    first = month()
    snap, roster = snapshot.load(first.year, first.month)
    leaves = Leave.query.order_by(Leave.start, Leave.id).all()
    cache = {(first.year, first.month): (snap, roster)}
    impact = {}
    for lv in leaves:
        if lv.status == "PENDING":
            hits = {}
            for r in service.month_rosters(lv.start, lv.end):
                s, _ = cache.setdefault((r.year, r.month), snapshot.load(r.year, r.month))
                if lv.employee_id in s.emps:
                    trial, gaps = leave_impact(s, lv.employee_id, lv.start, lv.end)
                    for b, d in gaps:
                        hits.setdefault((d, s.bps[b].brand, s.bps[b].brand_id), [trial, []])[1].append(b)
            impact[lv.id] = [(d, brand, suggest(t, b, d, limit=1)) for (d, brand, _), (t, b) in sorted(hits.items())]
    logs = ChangeLog.query.filter_by(roster_id=roster.id).order_by(ChangeLog.id.desc()).limit(60).all() if roster else []
    return page("changes.html", first, snap, roster, leaves=leaves, impact=impact, logs=logs,
                employees=Employee.query.filter_by(active=True).order_by(Employee.name).all())


@bp.post("/leave")
def add_leave():
    f = request.form
    try:
        start, end = date.fromisoformat(f["start"]), date.fromisoformat(f["end"])
    except ValueError:
        flash("Enter both dates.", "bad")
        return redirect(url_for("main.changes"))
    emp = db.session.get(Employee, f.get("employee_id", type=int) or 0)
    if not emp or end < start or (end - start).days > 90 or f.get("kind") not in ("LEAVE", "COMP_OFF", "UNAVAILABLE"):
        flash("Check the employee and dates. The end must be on or after the start, within 90 days.", "bad")
        return redirect(url_for("main.changes"))
    clash = Leave.query.filter(Leave.employee_id == emp.id, Leave.status != "REJECTED",
                               Leave.start <= end, Leave.end >= start).first()
    if clash:
        flash(f"{emp.name} already has a request from {nice(clash.start)} to {nice(clash.end)}.", "bad")
        return redirect(url_for("main.changes"))
    db.session.add(Leave(employee_id=emp.id, start=start, end=end, kind=f["kind"], note=f.get("note", "")[:160]))
    db.session.commit()
    flash("Request added. See its impact below before you approve it.", "good")
    return redirect(url_for("main.changes"))


@bp.post("/leave/<int:leave_id>/<action>")
def decide_leave(leave_id, action):
    lv = db.get_or_404(Leave, leave_id)
    if action == "approve" and lv.status == "PENDING":
        lv.status = "APPROVED"
        db.session.flush()
        service.sync_leave(lv, True)
        flash(f"Leave approved for {lv.employee.name}. The roster is updated; check the conflicts.", "good")
    elif action == "reject" and lv.status == "PENDING":
        lv.status = "REJECTED"
    elif action == "cancel" and lv.status == "APPROVED":
        lv.status = "REJECTED"
        db.session.flush()
        service.sync_leave(lv, False)
        flash(f"Leave cancelled. {lv.employee.name} is back at work on those days.", "good")
    else:
        abort(400)
    db.session.commit()
    return redirect(url_for("main.conflicts" if action == "approve" else "main.changes"))


# ---- export ----------------------------------------------------------------------
@bp.get("/export.csv")
def export():
    first, snap, roster = need_roster()
    pods = {p.id: p.name for p in Pod.query}
    safe = lambda t: "'" + t if t[:1] in "=+-@" else t  # stop spreadsheets running names as formulas
    buf = io.StringIO()
    out = csv.writer(buf)
    if request.args.get("kind") == "coverage":
        out.writerow(["Date", "Brand", "Process", "Required", "On duty", "People", "Status"])
        for d in snap.days:
            for b, x in snap.bps.items():
                if snap.need(b, d):
                    duty = snap.on_duty(b, d)
                    out.writerow([d, safe(x.brand), safe(x.process), snap.need(b, d), len(duty),
                                  safe(", ".join(snap.emps[e].name for e in duty)),
                                  "GAP" if snap.shortage(b, d) else "OK"])
    else:
        out.writerow(["Employee", "Role", "Pod", "Shift", *[f"{d:%d %b (%a)}" for d in snap.days]])
        for e in snap.emps.values():
            out.writerow([safe(e.name), e.role, safe(pods.get(e.pod_id, "")), e.shift.title(),
                          *[snap.status.get((e.id, d), "") for d in snap.days]])
    name = f"{'coverage' if request.args.get('kind') == 'coverage' else 'roster'}-{first:%Y-%m}.csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


@bp.post("/reset-demo")
def reset_demo():
    service.load_demo()
    session.pop("m", None)
    flash("Sample data restored.", "good")
    return redirect(url_for("main.overview"))
