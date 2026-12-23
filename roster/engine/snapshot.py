"""A plain in-memory copy of everything needed to plan one month.

The scheduler, checker and suggestion code only touch this object, never the
database. That keeps them easy to test and lets us try "what if" changes safely.
"""
import calendar
import copy
from dataclasses import dataclass, field
from datetime import date, timedelta


@dataclass
class Emp:
    id: int
    name: str
    pod_id: int | None = None
    role: str = "Executive"
    shift: str = "DAY"
    capacity: float = 8
    offs_per_week: int = 1
    off_day: int = 6
    off_fixed: bool = False
    can_backup: bool = False
    skills: frozenset = frozenset()


@dataclass
class BP:
    id: int
    brand_id: int
    brand: str
    process_id: int
    process: str
    pod_id: int | None = None
    calendar: str = "ALL_DAYS"
    shift: str = "DAY"
    hours: float = 2
    min_staff: int = 1
    min_by_weekday: dict = field(default_factory=dict)

    @property
    def label(self):
        return f"{self.brand} / {self.process}"


@dataclass
class Snapshot:
    year: int
    month: int
    emps: dict
    bps: dict
    assigned: dict                                  # bp_id -> [employee ids]
    holidays: dict = field(default_factory=dict)    # date -> name
    leave: dict = field(default_factory=dict)       # (emp, date) -> "L" / "CO", approved only
    special: dict = field(default_factory=dict)     # (bp, date) -> min staff
    status: dict = field(default_factory=dict)      # (emp, date) -> roster code
    locked: set = field(default_factory=set)        # (emp, date)
    covers: dict = field(default_factory=dict)      # (bp, date) -> {emp: locked}
    previous: dict = field(default_factory=dict)    # (emp, date) -> code, last days of previous month

    def __post_init__(self):
        n = calendar.monthrange(self.year, self.month)[1]
        self.days = [date(self.year, self.month, i + 1) for i in range(n)]
        self.emp_bps = {e: [] for e in self.emps}
        for bp, people in self.assigned.items():
            for e in people:
                self.emp_bps[e].append(bp)

    def clone(self):
        c = copy.copy(self)
        c.leave = dict(self.leave)
        c.status = dict(self.status)
        c.locked = set(self.locked)
        c.covers = {k: dict(v) for k, v in self.covers.items()}
        return c

    # ---- the brand's calendar -------------------------------------------------
    def need(self, bp_id, d):
        """How many people this brand process requires on this date (0 = closed)."""
        if (bp_id, d) in self.special:
            return self.special[bp_id, d]
        bp = self.bps[bp_id]
        holiday = d in self.holidays
        if holiday and bp.calendar in ("NO_HOLIDAYS", "NO_SUN_HOLIDAYS"):
            return 0
        if d.weekday() == 6 and bp.calendar == "NO_SUN_HOLIDAYS":
            return 0
        return int(bp.min_by_weekday.get(str(d.weekday()), bp.min_staff))

    # ---- the employee's day ---------------------------------------------------
    def works(self, e, d):
        return self.status.get((e, d)) == "W"

    def base_hours(self, e, d):
        """Hours of the employee's own brands that run on this date."""
        return sum(self.bps[b].hours for b in self.emp_bps[e] if self.need(b, d) > 0)

    def cover_hours(self, e, d):
        return sum(self.bps[b].hours for (b, day), who in self.covers.items() if day == d and e in who)

    def spare_hours(self, e, d):
        return self.emps[e].capacity - self.base_hours(e, d) - self.cover_hours(e, d)

    def on_duty(self, bp_id, d):
        """Everyone actually covering this brand process on this date."""
        own = [e for e in self.assigned.get(bp_id, []) if self.works(e, d)]
        extra = [e for e in self.covers.get((bp_id, d), {}) if self.works(e, d) and e not in own]
        return own + extra

    def shortage(self, bp_id, d):
        need = self.need(bp_id, d)
        return max(0, need - len(self.on_duty(bp_id, d))) if need else 0

    def gaps(self, days=None):
        """{(bp, date): people missing}"""
        out = {}
        for d in days or self.days:
            for b in self.bps:
                s = self.shortage(b, d)
                if s:
                    out[b, d] = s
        return out

    # ---- weeks (Monday to Sunday) ---------------------------------------------
    def weeks(self):
        out = {}
        for d in self.days:
            out.setdefault(d - timedelta(days=d.weekday()), []).append(d)
        return out

    def offs_due(self, e, monday, days):
        """(minimum, maximum) weekly offs for this employee within these days of one week.

        A week split between two months uses last month's roster when we have it, so
        nobody loses or gains an off at the boundary. Someone on leave for four or
        more days of the week does not also need a weekly off.
        """
        k = self.emps[e].offs_per_week
        before = [monday + timedelta(days=i) for i in range(7) if monday + timedelta(days=i) < self.days[0]]
        known = [self.previous.get((e, d)) for d in before]
        if before and all(known):
            k = max(0, k - known.count("WO"))
            required = True
        else:
            required = len(days) >= 4
        away = sum((e, d) in self.leave for d in days)
        if away >= 4 or away >= len(days):
            required = False
        k = min(k, len(days) - away)
        return (k if required else 0), k

    def streak_before(self, e):
        """Days already worked in a row when the month starts."""
        n, d = 0, self.days[0] - timedelta(days=1)
        while self.previous.get((e, d)) == "W":
            n, d = n + 1, d - timedelta(days=1)
        return n

    def longest_streak(self, e):
        """(length, last day) of the longest working run touching this month."""
        run, best, end = self.streak_before(e), 0, None
        for d in self.days:
            run = run + 1 if self.works(e, d) else 0
            if run > best:
                best, end = run, d
        return best, end


def load(year, month):
    """Read the month from the database into a Snapshot."""
    from sqlalchemy.orm import joinedload, selectinload

    from ..models import (Assignment, BrandProcess, Cover, Employee, Holiday, Leave, Roster,
                          RosterDay, SpecialDay)

    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    emps = {
        e.id: Emp(e.id, e.name, e.pod_id, e.role, e.shift, e.capacity_hours, e.offs_per_week,
                  e.off_day, e.off_fixed, e.can_backup, frozenset(p.id for p in e.skills))
        for e in Employee.query.filter_by(active=True).options(selectinload(Employee.skills)).order_by(Employee.id)
    }
    bps = {}
    query = BrandProcess.query.options(joinedload(BrandProcess.brand), joinedload(BrandProcess.process))
    for b in query.order_by(BrandProcess.brand_id, BrandProcess.id):
        if b.brand.active:
            bps[b.id] = BP(b.id, b.brand_id, b.brand.name, b.process_id, b.process.code, b.brand.pod_id,
                           b.calendar, b.shift, b.hours, b.min_staff, b.min_by_weekday or {})
    assigned = {b: [] for b in bps}
    for a in Assignment.query.order_by(Assignment.id):
        if a.brand_process_id in bps and a.employee_id in emps:
            assigned[a.brand_process_id].append(a.employee_id)

    holidays = {h.date: h.name for h in Holiday.query.filter(Holiday.date.between(first, last))}
    leave = {}
    for lv in Leave.query.filter(Leave.status == "APPROVED", Leave.start <= last, Leave.end >= first):
        d = max(lv.start, first)
        while d <= min(lv.end, last):
            if lv.employee_id in emps:
                leave[lv.employee_id, d] = "CO" if lv.kind == "COMP_OFF" else "L"
            d += timedelta(days=1)
    special = {(s.brand_process_id, s.date): s.min_staff
               for s in SpecialDay.query.filter(SpecialDay.date.between(first, last))}

    snap = Snapshot(year, month, emps, bps, assigned, holidays, leave, special)
    roster = Roster.query.filter_by(year=year, month=month).first()
    if roster:
        for r in RosterDay.query.filter_by(roster_id=roster.id):
            if r.employee_id in emps:
                snap.status[r.employee_id, r.date] = r.status
                if r.locked:
                    snap.locked.add((r.employee_id, r.date))
        for c in Cover.query.filter_by(roster_id=roster.id):
            if c.brand_process_id in bps and c.employee_id in emps:
                snap.covers.setdefault((c.brand_process_id, c.date), {})[c.employee_id] = c.locked

    prev_day = first - timedelta(days=1)
    prev = Roster.query.filter_by(year=prev_day.year, month=prev_day.month).first()
    if prev:
        for r in RosterDay.query.filter(RosterDay.roster_id == prev.id,
                                        RosterDay.date > first - timedelta(days=8)):
            snap.previous[r.employee_id, r.date] = r.status
    return snap, roster
