"""Fictional sample data: 34 employees, 22 brands, 4 pods, 5 processes.

18 of 22 brands (82%) have one dedicated employee. Four have two or three. It also
contains deliberate trouble (one evening reliever who takes leave, a pending leave
with a big impact) so the conflict screens have something real to show.
"""
from datetime import date

from .models import (Assignment, Brand, BrandProcess, Employee, Holiday, Leave, Pod, Process,
                     SpecialDay, db)

PROCESSES = [("CS", "Customer Support"), ("ACC", "Abandoned Cart Conversion"),
             ("NDR", "Non-Delivery Report"), ("RET", "Retention"), ("QA", "Order QA")]
HOLIDAYS = [(date(2026, 12, 25), "Christmas"), (date(2027, 1, 1), "New Year's Day"),
            (date(2027, 1, 14), "Makar Sankranti"), (date(2027, 1, 26), "Republic Day"),
            (date(2027, 5, 1), "Maharashtra Day"), (date(2027, 8, 15), "Independence Day")]

A, H, S = "ALL_DAYS", "NO_HOLIDAYS", "NO_SUN_HOLIDAYS"
SUN, MON, TUE, WED, THU, FRI, SAT = 6, 0, 1, 2, 3, 4, 5

# name, role, shift, preferred off, fixed?, can back up, daily hours
LEADS = [("Meera Kulkarni", SUN), ("Arjun Deshpande", SUN), ("Farah Sheikh", SUN), ("Nikhil Rao", SUN)]
RELIEVERS = [("Sana Qureshi", 0, "DAY", WED), ("Dev Malhotra", 1, "DAY", TUE),
             ("Kavya Nair", 2, "DAY", THU), ("Imran Pathan", 3, "EVENING", MON)]

# employee, pod, shift, preferred off, fixed, [(brand, {process: hours}, calendar)]
SINGLES = [
    ("Priya Sharma", 0, "DAY", SUN, False, [("GlowSkin", {"CS": 3, "ACC": 2, "NDR": 2}, A)]),
    ("Rahul Verma", 0, "DAY", SUN, False, [("UrbanThreads", {"CS": 4, "NDR": 3}, H)]),
    ("Sneha Patil", 0, "DAY", SAT, False, [("BrewBox Coffee", {"CS": 3, "RET": 2}, A)]),
    ("Aditya Joshi", 0, "DAY", SUN, True, [("PetPals", {"CS": 3, "ACC": 2}, S)]),
    ("Neha Gupta", 1, "DAY", SUN, False, [("FitFuel", {"CS": 3, "ACC": 2, "RET": 2}, A)]),
    ("Karan Mehta", 1, "DAY", SUN, False, [("LittleSprout", {"CS": 4, "NDR": 2}, H)]),
    ("Pooja Iyer", 1, "DAY", FRI, False, [("AuraJewels", {"CS": 3, "ACC": 3}, A)]),
    ("Rohan Bhosale", 1, "DAY", SUN, False, [("DeskCraft", {"CS": 2, "NDR": 1}, S), ("InkLeaf", {"CS": 2, "QA": 2}, S)]),
    ("Aisha Khan", 2, "DAY", SUN, False, [("SpiceRoute", {"CS": 3, "NDR": 2, "RET": 2}, A)]),
    ("Vikram Singh", 2, "DAY", SUN, False, [("TrailMate", {"CS": 4, "NDR": 2}, H)]),
    ("Ananya Das", 2, "DAY", MON, False, [("PureNest", {"CS": 3, "ACC": 2}, H)]),
    ("Siddharth More", 2, "DAY", SUN, False, [("SoleStory", {"CS": 3, "QA": 2}, S), ("KiteKids", {"CS": 2}, S)]),
    ("Tanvi Sawant", 3, "DAY", SAT, False, [("MistyMornings", {"CS": 3, "ACC": 2, "NDR": 2}, A)]),
    ("Harsh Vora", 3, "DAY", SUN, True, [("CableKart", {"CS": 4, "QA": 2}, S)]),
    ("Zoya Ansari", 3, "EVENING", SUN, False, [("MidnightMunch", {"CS": 5, "NDR": 2}, A)]),
    ("Yash Thakur", 3, "EVENING", SUN, False, [("GameVault", {"CS": 4, "RET": 2}, A)]),
]

# brand, pod, [(process, hours, calendar, minimum, {weekday: minimum}, [employees])]
MULTI = [
    ("NovaWear", 0, [("CS", 7, A, 1, {}, ["Isha Chavan", "Omkar Jadhav"]),
                     ("ACC", 5, H, 1, {}, ["Ritika Bose"]), ("NDR", 3, S, 1, {}, ["Ritika Bose"])]),
    ("HomeHarbor", 1, [("CS", 7, A, 1, {"0": 2}, ["Manav Shetty", "Divya Pillai"]),
                       ("NDR", 4, H, 1, {}, ["Gaurav Mishra"])]),
    ("VedaRoots", 2, [("CS", 6, A, 1, {}, ["Shruti Kamble"]), ("ACC", 5, S, 1, {}, ["Faizan Ali"])]),
    ("ByteBazaar", 3, [("CS", 7, H, 1, {}, ["Nisha Reddy", "Tejas Gawde"]),
                       ("NDR", 3, H, 1, {}, ["Gaurav Mishra"])]),
]
MULTI_OFF = {"Isha Chavan": SUN, "Omkar Jadhav": MON, "Ritika Bose": SUN, "Manav Shetty": SUN,
             "Divya Pillai": SAT, "Gaurav Mishra": SUN, "Shruti Kamble": SUN, "Faizan Ali": SUN,
             "Nisha Reddy": SUN, "Tejas Gawde": SAT}
MULTI_POD = {"Shruti Kamble": 2, "Faizan Ali": 2, "Nisha Reddy": 3, "Tejas Gawde": 3,
             "Isha Chavan": 0, "Omkar Jadhav": 0, "Ritika Bose": 0}


def seed():
    """Fill an empty database. Dates are fixed to January 2027 so results are repeatable."""
    procs = {code: Process(code=code, name=name) for code, name in PROCESSES}
    pods = [Pod(name=f"Pod {n}") for n in ("Alpha", "Bravo", "Coral", "Delta")]
    db.session.add_all([*procs.values(), *pods, *[Holiday(date=d, name=n) for d, n in HOLIDAYS]])
    db.session.flush()
    people = {}

    def add(name, pod, skills, **kw):
        e = Employee(name=name, pod_id=pods[pod].id, skills=[procs[s] for s in skills], **kw)
        db.session.add(e)
        people[name] = e
        return e

    everything = list(procs)
    for i, (name, off) in enumerate(LEADS):
        lead = add(name, i, everything, role="Pod Lead", off_day=off, can_backup=True, capacity_hours=5)
        db.session.flush()
        pods[i].lead_id = lead.id
    for name, pod, shift, off in RELIEVERS:
        add(name, pod, everything, role="Reliever", shift=shift, off_day=off, can_backup=True)

    def add_bp(brand, code, **kw):
        bp = BrandProcess(brand=brand, process=procs[code], **kw)
        db.session.add(bp)
        return bp

    for name, pod, shift, off, fixed, brands in SINGLES:
        skills = dict.fromkeys(code for _, p, _ in brands for code in p)
        e = add(name, pod, skills, shift=shift, off_day=off, off_fixed=fixed)
        for brand_name, work, cal in brands:
            brand = Brand(name=brand_name, pod_id=pods[pod].id)
            db.session.add(brand)
            for code, hours in work.items():
                bp = add_bp(brand, code, calendar=cal, shift=shift, hours=hours)
                db.session.add(Assignment(employee=e, brand_process=bp))

    skills = {}
    for _, _, rows in MULTI:
        for code, *_, names in rows:
            for n in names:
                skills.setdefault(n, []).append(code)
    for n, codes in skills.items():
        add(n, MULTI_POD.get(n, 1), set(codes), off_day=MULTI_OFF[n], can_backup=True)
    special = None
    for brand_name, pod, rows in MULTI:
        brand = Brand(name=brand_name, pod_id=pods[pod].id)
        db.session.add(brand)
        for code, hours, cal, low, by_day, names in rows:
            bp = add_bp(brand, code, calendar=cal, hours=hours, min_staff=low, min_by_weekday=by_day)
            if (brand_name, code) == ("NovaWear", "CS"):
                special = bp
            for n in names:
                db.session.add(Assignment(employee=people[n], brand_process=bp))
    db.session.flush()

    db.session.add(SpecialDay(brand_process_id=special.id, date=date(2027, 1, 23), min_staff=2, note="Weekend sale"))
    leave = lambda n, a, b, kind, status, note: Leave(
        employee_id=people[n].id, start=date(2027, 1, a), end=date(2027, 1, b), kind=kind, status=status, note=note)
    db.session.add_all([
        leave("Aisha Khan", 11, 13, "LEAVE", "APPROVED", "Family function"),
        leave("Imran Pathan", 15, 18, "LEAVE", "APPROVED", "Travelling home"),
        leave("Tejas Gawde", 20, 20, "COMP_OFF", "APPROVED", "Worked on Christmas"),
        leave("Divya Pillai", 27, 29, "LEAVE", "APPROVED", "Exams"),
        leave("Priya Sharma", 21, 22, "LEAVE", "PENDING", "Medical appointment"),
        leave("Zoya Ansari", 16, 16, "LEAVE", "PENDING", "Wedding, while the evening reliever is away"),
        leave("Rohan Bhosale", 6, 6, "LEAVE", "PENDING", "Personal work"),
    ])
    db.session.commit()
