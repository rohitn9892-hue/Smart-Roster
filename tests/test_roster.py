"""Rules are tested on tiny teams where the right answer is obvious, then on the sample company."""
from datetime import date, timedelta

import pytest

from roster import create_app
from roster.engine.checker import MUST, check, leave_impact
from roster.engine.snapshot import BP, Emp, Snapshot, load
from roster.engine.solver import solve
from roster.engine.suggest import suggest
from roster.models import Employee, Leave, Roster, db

SKILL = frozenset([1])


def team(emps, bps, assigned, **kw):
    snap = Snapshot(2027, 1, {e.id: e for e in emps}, {b.id: b for b in bps}, assigned, **kw)
    return snap


def plan(snap):
    p = solve(snap, seconds=10)
    snap.status, snap.covers = p.status, p.covers
    return snap


def kinds(snap):
    return {i.kind for i in check(snap) if i.level == MUST}


def test_calendars_decide_when_a_brand_is_open():
    ph, sunday, monday = date(2027, 1, 26), date(2027, 1, 3), date(2027, 1, 4)
    bps = [BP(1, 1, "A", 1, "CS"), BP(2, 1, "A", 2, "NDR", calendar="NO_HOLIDAYS"),
           BP(3, 2, "B", 1, "CS", calendar="NO_SUN_HOLIDAYS", min_by_weekday={"0": 2})]
    s = team([], bps, {1: [], 2: [], 3: []}, holidays={ph: "PH"}, special={(1, monday): 0})
    assert [s.need(b, ph) for b in (1, 2, 3)] == [1, 0, 0]
    assert [s.need(b, sunday) for b in (1, 2, 3)] == [1, 1, 0]
    assert s.need(3, monday) == 2 and s.need(1, monday) == 0


def test_single_person_365_brand_without_backup_reports_gaps_and_keeps_weekly_off():
    s = plan(team([Emp(1, "Solo", skills=SKILL)], [BP(1, 1, "A", 1, "CS")], {1: [1]}))
    assert kinds(s) == {"Coverage gap"}              # the weekly off is never sacrificed
    assert 4 <= len(s.gaps()) <= 5                   # one per week, no more than needed
    assert "Nobody else is trained" in next(i for i in check(s, True) if i.kind == "Coverage gap").detail


def test_backup_closes_the_gap():
    people = [Emp(1, "Solo", skills=SKILL), Emp(2, "Backup", role="Reliever", can_backup=True, skills=SKILL)]
    s = plan(team(people, [BP(1, 1, "A", 1, "CS")], {1: [1]}))
    assert not s.gaps() and not kinds(s)


@pytest.mark.parametrize("change", [dict(shift="EVENING"), dict(skills=frozenset()), dict(capacity=1)])
def test_unsuitable_backup_is_never_used(change):
    backup = Emp(**{**dict(id=2, name="B", role="Reliever", can_backup=True, skills=SKILL), **change})
    s = plan(team([Emp(1, "Solo", skills=SKILL), backup], [BP(1, 1, "A", 1, "CS")], {1: [1]}))
    assert s.gaps() and not s.covers


def test_coverage_beats_preference_but_not_a_fixed_off():
    bp, both = BP(1, 1, "A", 1, "CS"), {1: [1, 2]}
    s = plan(team([Emp(i, f"E{i}", off_day=6, skills=SKILL) for i in (1, 2)], [bp], both))
    assert not s.gaps() and any(i.kind == "Preferred off missed" for i in check(s))
    s = plan(team([Emp(i, f"E{i}", off_day=6, off_fixed=True, skills=SKILL) for i in (1, 2)], [bp], both))
    assert {d.weekday() for _, d in s.gaps()} == {6} and "Fixed off broken" not in kinds(s)


def test_shared_brand_survives_one_absence_and_solo_brand_does_not():
    d = date(2027, 1, 13)
    s = team([Emp(i, f"E{i}", skills=SKILL) for i in (1, 2, 3)],
             [BP(1, 1, "Shared", 1, "CS"), BP(2, 2, "Solo", 1, "CS")], {1: [1, 2], 2: [3]})
    s.status = {(e, x): "W" for e in s.emps for x in s.days}
    assert leave_impact(s, 1, d, d)[1] == {}
    assert leave_impact(s, 3, d, d)[1] == {(2, d): 1}


def test_month_boundary_counts_previous_days():
    prev = {(1, date(2026, 12, 31) - timedelta(days=i)): "W" for i in range(4)}
    s = team([Emp(1, "Solo", skills=SKILL)], [BP(1, 1, "A", 1, "CS")], {1: [1]}, previous=prev)
    plan(s)
    assert "Too many days in a row" not in kinds(s)
    assert "WO" in [s.status[1, d] for d in s.days[:3]]


def test_setup_problems_are_found_before_generating():
    s = team([Emp(1, "Busy", shift="EVENING")], [BP(1, 1, "A", 1, "CS", hours=9), BP(2, 2, "B", 1, "CS")],
             {1: [1], 2: []})
    assert kinds(s) == {"Shift clash", "Skill missing", "Overlapping work", "Nobody assigned"}


# ---- the sample company, through the real app ---------------------------------------
@pytest.fixture(scope="module")
def client(tmp_path_factory):
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path_factory.mktemp('db')}/t.db"})
    with app.app_context():
        from roster.service import load_demo
        load_demo()
        yield app.test_client()


def snap_now():
    db.session.expire_all()
    return load(2027, 1)[0]


def test_sample_matches_the_brief(client):
    s = snap_now()
    teams = {}
    for b, bp in s.bps.items():
        teams.setdefault(bp.brand, set()).update(s.assigned[b])
    assert len(s.emps) >= 30
    assert 0.75 <= sum(len(t) == 1 for t in teams.values()) / len(teams) <= 0.85
    assert not [i for i in check(s) if i.level == MUST]


def test_every_page_opens(client):
    paths = ["/", "/conflicts", "/changes", "/setup/", "/setup/employees/9", "/setup/employees/new", "/setup/brands",
             "/setup/brands/1", "/setup/other", "/export.csv", "/export.csv?kind=coverage", "/health",
             "/roster/day?e=9&d=2027-01-05", "/roster/cover?b=1&d=2027-01-05"]
    paths += [f"/roster?view={v}" for v in ("company", "pod", "brand", "process", "employee")]
    for p in paths:
        assert client.get(p).status_code == 200, p
    assert client.get("/roster/day?e=9&d=2030-01-05").status_code == 404


def test_leave_creates_gap_and_repair_fixes_it_with_few_changes(client):
    before = snap_now()
    lv = Leave.query.join(Employee).filter(Employee.name == "Priya Sharma").one()
    client.post(f"/leave/{lv.id}/approve")
    broken = snap_now()
    assert {broken.bps[b].brand for b, _ in broken.gaps()} == {"GlowSkin"}
    client.post("/repair")
    assert snap_now().gaps() == broken.gaps()        # a proposal alone changes nothing
    client.post("/repair/apply")
    fixed = snap_now()
    assert not [i for i in check(fixed) if i.level == MUST]
    week = {date(2027, 1, 18) + timedelta(days=i) for i in range(7)}
    assert all(d in week for (e, d), c in fixed.status.items() if before.status[e, d] != c)


def test_manual_edit_is_checked_and_survives_regeneration(client):
    s = snap_now()
    zoya = next(e.id for e in s.emps.values() if e.name == "Zoya Ansari")
    d = next(d for d in s.days if d.day > 18 and s.works(zoya, d) and d.weekday() < 5)
    html = client.post("/roster/day", data=dict(e=zoya, d=d, status="WO"), follow_redirects=True).text
    assert "creates a coverage gap: MidnightMunch" in html
    client.post("/generate", data={"keep": "on"})
    s = snap_now()
    assert s.status[zoya, d] == "WO" and (zoya, d) in s.locked


def test_new_rule_after_generation_is_flagged_and_publish_is_guarded(client):
    s = snap_now()
    b = next(b for b, x in s.bps.items() if x.brand == "PetPals")
    client.post(f"/setup/process/{b}/rules", data=dict(calendar="ALL_DAYS", shift="DAY", hours=3, min_staff=1))
    s = snap_now()
    gaps = [k for k in s.gaps() if k[0] == b]
    assert gaps
    client.post("/publish")
    assert Roster.query.one().status == "DRAFT"
    option = suggest(s, [b], gaps[0][1])[0]
    client.post("/roster/fix", data=dict(e=option["emp"], d=gaps[0][1], bps=b, swap=option["swap_to"] or ""))
    assert gaps[0] not in snap_now().gaps()
    client.post("/publish", data={"note": "Client agreed"})
    db.session.expire_all()
    assert Roster.query.one().status == "PUBLISHED"
