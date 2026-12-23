"""Finds people who could fill a coverage gap, and explains why when nobody can."""
from datetime import timedelta

from .solver import MAX_STREAK, qualified


def suggest(snap, bp_ids, d, limit=3):
    """Ranked fixes. First people who can take the whole gap, else part of it."""
    options = _options(snap, bp_ids, d)
    if not options and len(bp_ids) > 1:
        for b in bp_ids:
            options += _options(snap, [b], d)[:1]
    return sorted(options, key=lambda o: o["score"])[:limit]


def _options(snap, bp_ids, d):
    out = []
    pod = snap.bps[bp_ids[0]].pod_id
    procs = ", ".join(snap.bps[b].process for b in bp_ids)
    for e, emp in snap.emps.items():
        code = snap.status.get((e, d))
        own = [b for b in bp_ids if e in snap.assigned[b]]
        extra = [b for b in bp_ids if b not in own]
        if code not in ("W", "WO", "PH") or not all(qualified(snap, e, b) for b in bp_ids):
            continue
        if code == "W" and (own or any(e in snap.covers.get((b, d), {}) for b in bp_ids)):
            continue
        spare = snap.spare_hours(e, d)
        if spare < sum(snap.bps[b].hours for b in extra):
            continue
        score = {"Reliever": 0, "Executive": 2, "Pod Lead": 3}.get(emp.role, 2) + (emp.pod_id != pod)
        base = {"emp": e, "name": emp.name, "bps": bp_ids, "swap_to": None}
        if code == "W":
            out.append(base | {"score": score, "text": f"{emp.name} is working with {spare:g}h free and knows {procs}."})
        elif (e, d) in snap.locked:
            continue
        elif code == "PH":
            trial = snap.clone()
            trial.status[e, d] = "W"
            if trial.longest_streak(e)[0] <= MAX_STREAK:
                out.append(base | {"score": score + 5, "text": f"{emp.name} is off for the holiday but could work it "
                                                               "and earn a comp-off."})
        elif not emp.off_fixed:
            new_off = _other_off(snap, e, d, bp_ids)
            if new_off:
                out.append(base | {"score": score + 10, "swap_to": new_off.isoformat(),
                                   "text": f"{emp.name} is on weekly off. Move it to {new_off:%a} {new_off.day} "
                                           f"{new_off:%b}; no other brand loses cover."})
    return out


def _other_off(snap, e, d, bp_ids):
    """Another day in the same week where this person can be off without a new gap."""
    monday = d - timedelta(days=d.weekday())
    for day in (monday + timedelta(days=i) for i in range(7)):
        if day == d or not snap.works(e, day) or (e, day) in snap.locked or day in snap.holidays:
            continue
        trial = snap.clone()
        apply_option(trial, e, bp_ids, d, day)
        if trial.longest_streak(e)[0] > MAX_STREAK:
            continue
        if sum(trial.gaps([day]).values()) <= sum(snap.gaps([day]).values()):
            return day
    return None


def apply_option(snap, e, bp_ids, d, swap_to=None):
    """Apply a fix to a snapshot (the web layer saves it afterwards)."""
    if swap_to:
        snap.status[e, swap_to] = "WO"
        for (b, day), who in list(snap.covers.items()):
            if day == swap_to:
                who.pop(e, None)
    snap.status[e, d] = "W"
    for b in bp_ids:
        if e not in snap.assigned[b]:
            snap.covers.setdefault((b, d), {})[e] = True


def why_no_backup(snap, bp_ids, d):
    """Count why each trained person was ruled out, so the manager knows what to fix."""
    procs = "/".join(snap.bps[b].process for b in bp_ids)
    trained = [e for e in snap.emps if all(snap.bps[b].process_id in snap.emps[e].skills for b in bp_ids)
               and not any(e in snap.assigned[b] for b in bp_ids)]
    if not trained:
        return f"Nobody else is trained for {procs}. Cross-train a backup or hire a reliever."
    reasons = {}
    for e in trained:
        code = snap.status.get((e, d))
        if snap.emps[e].shift != snap.bps[bp_ids[0]].shift:
            why = "on another shift"
        elif code in ("L", "CO"):
            why = "on leave"
        elif code in ("WO", "PH"):
            why = "off, and moving the off breaks another rule or brand"
        else:
            why = "already full that day"
        reasons[why] = reasons.get(why, 0) + 1
    listed = ", ".join(f"{n} {why}" for why, n in sorted(reasons.items(), key=lambda x: -x[1]))
    return (f"No automatic fix: of {len(trained)} other people trained for {procs}, {listed}. "
            "Options: move a leave, train someone on this shift, or agree a closure with the brand.")
