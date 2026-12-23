"""Checks a roster against every rule, without trusting the scheduler.

It reads only the saved roster and the current rules. So it catches problems no
matter where they came from: the scheduler, a manual edit, a new leave or a brand
changing its calendar after the roster was made.
"""
from dataclasses import dataclass, field
from datetime import date

from .solver import MAX_STREAK, qualified
from .suggest import suggest, why_no_backup

MUST, PREF = "Mandatory", "Preference"
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
REASON = {"WO": "on weekly off", "PH": "off for the public holiday", "L": "on leave",
          "CO": "on comp-off", None: "not in the roster yet"}


def nice(d):
    return f"{d:%a} {d.day} {d:%b}"


@dataclass
class Issue:
    kind: str
    level: str
    title: str
    detail: str
    day: date | None = None
    brand_id: int | None = None
    emp_id: int | None = None
    bp_ids: list = field(default_factory=list)
    options: list = field(default_factory=list)


def check(snap, with_options=False):
    issues = setup_issues(snap)
    if snap.status:
        issues += coverage_issues(snap, with_options) + employee_issues(snap)
    issues.sort(key=lambda i: (i.level != MUST, i.kind != "Coverage gap", i.day or date.min))
    return issues


def coverage_issues(snap, with_options):
    """One issue per brand per day, so a single absence is one problem, not three."""
    grouped = {}
    for (b, d), missing in snap.gaps().items():
        grouped.setdefault((snap.bps[b].brand_id, d), []).append((b, missing))
    out = []
    for (brand_id, d), items in grouped.items():
        bps = [b for b, _ in items]
        brand = snap.bps[bps[0]].brand
        parts = [f"{snap.bps[b].process} has {len(snap.on_duty(b, d))} of {snap.need(b, d)}" for b in bps]
        people = dict.fromkeys(e for b in bps for e in snap.assigned[b])
        away = [f"{snap.emps[e].name} is {REASON[snap.status.get((e, d))]}" for e in people if not snap.works(e, d)]
        empty = all(not snap.on_duty(b, d) for b in bps)
        detail = "; ".join(parts) + ". "
        detail += (", ".join(away) + ". ") if away else ("Nobody is assigned. " if not people else
                                                       "Everyone assigned is working, but that is not enough. ")
        options = suggest(snap, bps, d) if with_options else []
        if with_options and not options:
            detail += why_no_backup(snap, bps, d)
        out.append(Issue("Coverage gap", MUST, f"{brand} {'has nobody' if empty else 'is short'} on {nice(d)}",
                         detail, d, brand_id, None, bps, options))
    return out


def employee_issues(snap):
    out = []
    for e, emp in snap.emps.items():
        add = lambda kind, level, title, detail, d=None: out.append(
            Issue(kind, level, title, detail, d, None, e))
        missed = []
        for d in snap.days:
            code = snap.status.get((e, d))
            if code is None:
                continue
            if code == "W" and (e, d) in snap.leave:
                add("Leave clash", MUST, f"{emp.name} is rostered during leave on {nice(d)}",
                    "Approved leave must be respected. Mark the day as leave, or cancel the leave.", d)
            if code == "PH" and d not in snap.holidays:
                add("Holiday removed", MUST, f"{emp.name} has a holiday off on {nice(d)}, which is not a holiday",
                    "The holiday list changed after this roster was made. Run a repair.", d)
            if emp.off_fixed and code == "W" and d.weekday() == emp.off_day:
                add("Fixed off broken", MUST, f"{emp.name} works on a fixed off day, {nice(d)}",
                    f"{DAY_NAMES[emp.off_day]} is a fixed weekly off for this employee.", d)
            if code == "WO" and d.weekday() != emp.off_day and not emp.off_fixed:
                missed.append(d)
            if code == "W":
                extra = snap.cover_hours(e, d)
                total = snap.base_hours(e, d) + extra
                if extra and total > emp.capacity:
                    add("Overloaded", MUST, f"{emp.name} has {total:g}h of work on {nice(d)}",
                        f"The daily limit is {emp.capacity:g}h. Remove a cover or give it to someone else.", d)
        for monday, days in snap.weeks().items():
            if not all((e, d) in snap.status for d in days):
                continue
            low, high = snap.offs_due(e, monday, days)
            got = sum(snap.status[e, d] == "WO" for d in days)
            span = f"{nice(days[0])} to {nice(days[-1])}"
            if got < low:
                add("Weekly off missing", MUST, f"{emp.name} gets {got} of {low} weekly offs, {span}",
                    "Everyone needs their weekly off, even when a brand runs 365 days.", days[0])
            elif got > high:
                add("Too many offs", MUST, f"{emp.name} has {got} weekly offs, {span}",
                    f"The limit is {high} in this week.", days[0])
        streak, end = snap.longest_streak(e)
        if streak > MAX_STREAK:
            add("Too many days in a row", MUST, f"{emp.name} works {streak} days in a row, up to {nice(end)}",
                f"The limit is {MAX_STREAK}.", end)
        if missed:
            add("Preferred off missed", PREF,
                f"{emp.name} gets a different weekly off in {len(missed)} week{'s' * (len(missed) > 1)}",
                f"Prefers {DAY_NAMES[emp.off_day]}; got {', '.join(nice(d) for d in missed)}. "
                "Coverage takes priority over this preference.", missed[0])
    for (b, d), who in snap.covers.items():
        for e in who:
            if snap.need(b, d) and not qualified(snap, e, b):
                bp, emp = snap.bps[b], snap.emps[e]
                reason = "a different shift" if emp.shift != bp.shift else f"no {bp.process} skill"
                out.append(Issue("Wrong backup", MUST, f"{emp.name} cannot cover {bp.label} on {nice(d)}",
                                 f"They have {reason}.", d, bp.brand_id, e, [b]))
    return out


def setup_issues(snap):
    """Problems in the setup itself, visible before any roster exists."""
    out = []
    for b, bp in snap.bps.items():
        people = snap.assigned[b]
        if not people:
            out.append(Issue("Nobody assigned", MUST, f"{bp.label} has no employee assigned",
                             "Assign someone on the brand's page.", None, bp.brand_id, None, [b]))
            continue
        for e in people:
            emp = snap.emps[e]
            if emp.shift != bp.shift:
                out.append(Issue("Shift clash", MUST, f"{emp.name} cannot work {bp.label}",
                                 f"The process runs on the {bp.shift.lower()} shift and {emp.name} is on the "
                                 f"{emp.shift.lower()} shift.", None, bp.brand_id, e, [b]))
            if bp.process_id not in emp.skills:
                out.append(Issue("Skill missing", MUST, f"{emp.name} is not trained for {bp.label}",
                                 "Add the skill to the employee, or assign someone else.", None, bp.brand_id, e, [b]))
    for e, emp in snap.emps.items():
        peak = max((snap.base_hours(e, d) for d in snap.days), default=0)
        if peak > emp.capacity:
            brands = ", ".join(dict.fromkeys(snap.bps[b].brand for b in snap.emp_bps[e]))
            out.append(Issue("Overlapping work", MUST, f"{emp.name} is assigned {peak:g}h of work a day",
                             f"The daily limit is {emp.capacity:g}h. Assigned brands: {brands}.", None, None, e))
    return out


def coverage_percent(snap):
    required = sum(snap.need(b, d) for b in snap.bps for d in snap.days)
    return 100 * (required - sum(snap.gaps().values())) / required if required else 100.0


def leave_impact(snap, emp_id, start, end):
    """What would break if this person were away? Compares gaps before and after."""
    trial = snap.clone()
    days = [d for d in snap.days if start <= d <= end]
    before = snap.gaps(days)
    for d in days:
        trial.status[emp_id, d] = "L"
    after = trial.gaps(days)
    return trial, {k: v for k, v in after.items() if v > before.get(k, 0)}
