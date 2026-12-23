"""Roster generation with Google OR-Tools CP-SAT.

We describe the rules, the solver finds the best plan. For each employee and day
there is a yes/no "works" and a yes/no "weekly off". For each brand process and
day there are yes/no "this backup covers it" decisions.

Mandatory rules are either impossible to break (leave, hours, skills, shift) or
have a very large penalty, so when they cannot all be met we still get a roster
with the smallest possible gap, and the checker reports that gap. Preferences
have small penalties, so coverage always wins over a preferred off day.

Two things keep it fast enough for a small free server:
* Processes of one brand with the same people and calendar are covered as one block.
  Only if that leaves a gap does a second pass try splitting them between backups.
* A repair only reopens the weeks that have a problem. Other weeks stay untouched.
"""
import os
import time
from dataclasses import dataclass
from datetime import timedelta

from ortools.sat.python import cp_model

MAX_STREAK = 6

# Penalties, from "never do this" to "nice to have"
P_REST = 20000        # no weekly off, or more than 6 days in a row
P_FIXED_OFF = 10000   # working on a contractually fixed off day
P_GAP = 2000          # one person short on one brand process for one day
P_EMPTY = 1000        # extra, when nobody at all is there
P_CHANGE_DAY = 40     # repair only: changing someone's existing day
P_CHANGE_COVER = 15   # repair only: a backup who was not already planned
P_PREF_OFF = 10       # weekly off is not on the preferred day
P_UNFAIR = 15         # per missed preference of the worst-off employee
P_HOLIDAY_WORK = 8    # working on a holiday when not needed
P_OFF_ON_HOLIDAY = 12 # weekly off placed on a public holiday, so the person loses one
P_IDLE = 6            # working on a day when none of their brands run
P_COVER = {"Reliever": 1, "Executive": 4, "Pod Lead": 6}
P_OTHER_POD = 2
MAX_BACKUPS = 8       # best candidates considered per brand process


@dataclass
class Plan:
    status: dict      # (emp, date) -> code
    covers: dict      # (bp, date) -> {emp: locked}
    solver_status: str
    seconds: float


def qualified(snap, e, bp_id):
    """Mandatory conditions for covering a brand process."""
    emp, bp = snap.emps[e], snap.bps[bp_id]
    return bp.process_id in emp.skills and emp.shift == bp.shift


def backup_pool(snap, bp_id):
    """People the scheduler may use as backup on its own, best first."""
    bp = snap.bps[bp_id]
    pool = [e for e, emp in snap.emps.items()
            if emp.can_backup and e not in snap.assigned[bp_id] and qualified(snap, e, bp_id)]
    pool.sort(key=lambda e: (P_COVER.get(snap.emps[e].role, 4)
                             + P_OTHER_POD * (snap.emps[e].pod_id != bp.pod_id), e))
    return pool[:MAX_BACKUPS]


def blocks(snap, repair, grouped):
    """Brand processes that can be treated as one job: same brand, people, shift and needs."""
    out = {}
    for b, bp in snap.bps.items():
        planned = tuple(
            tuple(sorted(e for e, locked in snap.covers.get((b, d), {}).items() if locked or repair))
            for d in snap.days)
        needs = tuple(snap.need(b, d) for d in snap.days)
        key = (bp.brand_id, bp.shift, tuple(sorted(snap.assigned[b])), needs, planned)
        out.setdefault(key if grouped else b, []).append(b)
    return list(out.values())


def problem_weeks(snap):
    """Mondays of the weeks that contain a gap, a broken off rule or missing days."""
    bad = {d - timedelta(days=d.weekday()) for _, d in snap.gaps()}
    for e in snap.emps:
        for monday, days in snap.weeks().items():
            codes = [snap.status.get((e, d)) for d in days]
            low, high = snap.offs_due(e, monday, days)
            clash = any((snap.leave.get((e, d)) or c) != c for d, c in zip(days, codes))
            clash = clash or any(c == "PH" and d not in snap.holidays for d, c in zip(days, codes))
            overload = any(c == "W" and snap.cover_hours(e, d) and snap.spare_hours(e, d) < 0
                           for d, c in zip(days, codes))
            if None in codes or clash or overload or not low <= codes.count("WO") <= high:
                bad.add(monday)
        streak, end = snap.longest_streak(e)
        if streak > MAX_STREAK:
            bad |= {end - timedelta(days=end.weekday()), end - timedelta(days=end.weekday() + 7)}
    return bad


def solve(snap, repair=False, frozen_before=None, seconds=None):
    """Return a Plan. With repair=True stay as close as possible to the current roster."""
    budget = float(seconds or os.getenv("SOLVER_SECONDS", 20))
    started = time.monotonic()
    trial = snap.clone()
    draft = None
    if not repair:
        # Quick draft, one week at a time, so even a slow server starts from a valid roster
        for monday in snap.weeks():
            draft = _solve(trial, False, frozen_before, 4, grouped=True, week=monday)
            trial.status, trial.covers = draft.status, draft.covers
    plan = _solve(snap, repair, frozen_before, budget * 0.7, grouped=True, hint=draft)
    trial.status, trial.covers = plan.status, plan.covers
    if trial.gaps():
        second = _solve(trial, True, frozen_before, budget * 0.3, grouped=False)
        plan = Plan(second.status, second.covers, plan.solver_status, 0)
    plan.seconds = round(time.monotonic() - started, 1)
    return plan


def _solve(snap, repair, frozen_before, seconds, grouped, week=None, hint=None):
    """One CP-SAT run. `week` plans only that week, keeping earlier weeks as they are."""
    m = cp_model.CpModel()
    cost = []
    works, off = {}, {}
    calendar = [d for d in snap.days if not week or d < week + timedelta(days=7)]
    weeks = {k: v for k, v in snap.weeks().items() if not week or k <= week}
    hint_status = hint.status if hint else snap.status
    hint_covers = hint.covers if hint else snap.covers
    open_weeks = problem_weeks(snap) if repair else None

    def frozen(d):
        if frozen_before and d < frozen_before and snap.status:
            return True
        if week:
            return d < week
        return repair and d - timedelta(days=d.weekday()) not in open_weeks

    # 1. Every employee's day -------------------------------------------------------
    for e, emp in snap.emps.items():
        for d in calendar:
            w = works[e, d] = m.new_bool_var(f"w{e}_{d.day}")
            o = off[e, d] = m.new_bool_var(f"o{e}_{d.day}")
            fixed = snap.status.get((e, d)) if ((e, d) in snap.locked or frozen(d)) else None
            if fixed and (e, d) not in snap.leave:           # keep manual edits and past days
                m.add(w == (fixed == "W"))
                m.add(o == (fixed == "WO"))
                continue
            if (e, d) in snap.leave:                         # approved leave always wins
                m.add(w == 0)
                m.add(o == 0)
                continue
            if d in snap.holidays:
                m.add(w + o <= 1)                            # neither = public holiday off
                cost.append(P_HOLIDAY_WORK * w)
                cost.append(P_OFF_ON_HOLIDAY * o)
            else:
                m.add(w + o == 1)
            if snap.emp_bps[e] and snap.base_hours(e, d) == 0:
                cost.append(P_IDLE * w)
            if emp.off_day != d.weekday():
                cost.append((P_FIXED_OFF if emp.off_fixed else P_PREF_OFF) * o)
            elif emp.off_fixed:
                cost.append(P_FIXED_OFF * w)

        # 2. Weekly offs and maximum days in a row
        for monday, days in weeks.items():
            low, high = snap.offs_due(e, monday, days)
            total = sum(off[e, d] for d in days)
            short, extra = m.new_int_var(0, 7, ""), m.new_int_var(0, 7, "")
            m.add(total + short >= low)
            m.add(total - extra <= high)
            cost += [P_REST * short, P_REST * extra]
        carried = snap.streak_before(e)
        run = [1] * min(carried, MAX_STREAK) + [works[e, d] for d in calendar]
        for i in range(len(run) - MAX_STREAK):
            window = run[i:i + MAX_STREAK + 1]
            slack = m.new_bool_var("")
            m.add(sum(window) <= MAX_STREAK + slack)
            cost.append(P_REST * slack)

    # 3. Fairness: keep the unluckiest person's missed preferences low
    worst = m.new_int_var(0, 31, "worst")
    for e, emp in snap.emps.items():
        if not emp.off_fixed:
            m.add(worst >= sum(off[e, d] for d in calendar if d.weekday() != emp.off_day))
    cost.append(P_UNFAIR * worst)

    # 4. Coverage of every brand process on every day it operates ----------------------
    cover, load = {}, {}
    for block in blocks(snap, repair, grouped):
        first = block[0]
        pod, people = snap.bps[first].pod_id, snap.assigned[first]
        hours = sum(snap.bps[b].hours for b in block)
        pool = [e for e in backup_pool(snap, first) if all(qualified(snap, e, b) for b in block)]
        for d in calendar:
            need = snap.need(first, d)
            if not need:
                continue
            existing = snap.covers.get((first, d), {})
            keep = {e for e, locked in existing.items() if locked or frozen(d)}
            terms = [works[e, d] for e in people]
            for e in keep if frozen(d) else dict.fromkeys(pool + list(keep)):
                if (e, d) in snap.leave or e in people:
                    continue
                if snap.base_hours(e, d) + hours > snap.emps[e].capacity and e not in keep:
                    continue
                c = m.new_bool_var(f"c{first}_{d.day}_{e}")
                for b in block:
                    cover[b, d, e] = c
                m.add_implication(c, works[e, d])
                if e in keep:
                    m.add(c == works[e, d])
                m.add_hint(c, e in hint_covers.get((first, d), {}))
                terms.append(c)
                load.setdefault((e, d), []).append((hours, c, e in keep))
                price = P_COVER.get(snap.emps[e].role, 4) + P_OTHER_POD * (snap.emps[e].pod_id != pod)
                if repair and e not in existing:
                    price += P_CHANGE_COVER
                cost.append(price * len(block) * c)
            missing = m.new_int_var(0, need, "")
            m.add(sum(terms) + missing >= need)
            empty = m.new_bool_var("")
            m.add(sum(terms) + empty >= 1)
            cost += [P_GAP * len(block) * missing, P_EMPTY * len(block) * empty]

    # 5. A backup cannot exceed their daily hours
    for (e, d), items in load.items():
        kept = sum(h for h, _, k in items if k)
        spare = max(snap.emps[e].capacity - snap.base_hours(e, d), kept)
        m.add(sum(round(h * 4) * c for h, c, _ in items) <= round(spare * 4))

    # 6. Repair mode: do not disturb what is already planned
    if repair:
        for key, code in snap.status.items():
            if key in works and key not in snap.leave:
                cost.append(P_CHANGE_DAY * (1 - works[key] if code == "W" else works[key]))
    for key, w in works.items():
        if key in hint_status:
            m.add_hint(w, hint_status[key] == "W")
            m.add_hint(off[key], hint_status[key] == "WO")

    m.minimize(sum(cost))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_workers = int(os.getenv("SOLVER_WORKERS", 4))
    solver.parameters.relative_gap_limit = 0.03
    result = solver.solve(m)
    if result not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError("The scheduler ran out of time. Try again or raise SOLVER_SECONDS.")

    if os.getenv("SOLVER_DEBUG"):
        print(solver.status_name(result), solver.objective_value, solver.best_objective_bound, solver.wall_time)
    status = {}
    for (e, d), w in works.items():
        if (e, d) in snap.leave:
            status[e, d] = snap.leave[e, d]
        elif solver.value(w):
            status[e, d] = "W"
        elif solver.value(off[e, d]):
            status[e, d] = "WO"
        else:
            old = snap.status.get((e, d))
            status[e, d] = "PH" if d in snap.holidays else (old if old in ("L", "CO") else "WO")
    covers = {}
    for (b, d, e), c in cover.items():
        if solver.value(c):
            covers.setdefault((b, d), {})[e] = snap.covers.get((b, d), {}).get(e, False)
    return Plan(status, covers, solver.status_name(result), solver.wall_time)


def diff(snap, plan):
    """Plain list of what a plan would change, used for the approval preview."""
    days, covers = [], []
    for (e, d), code in sorted(plan.status.items(), key=lambda x: (x[0][1], x[0][0])):
        old = snap.status.get((e, d))
        if old != code:
            days.append({"emp": e, "date": d.isoformat(), "old": old, "new": code})
    for key in sorted(set(snap.covers) | set(plan.covers), key=lambda k: (k[1], k[0])):
        before, after = snap.covers.get(key, {}), plan.covers.get(key, {})
        for e in sorted(set(after) - set(before)):
            covers.append({"bp": key[0], "date": key[1].isoformat(), "emp": e, "add": True})
        for e in sorted(set(before) - set(after)):
            covers.append({"bp": key[0], "date": key[1].isoformat(), "emp": e, "add": False})
    return {"days": days, "covers": covers}
