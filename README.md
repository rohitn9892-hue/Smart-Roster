# Smart Roster

Plans monthly rosters for a customer operations team that runs support, abandoned cart, NDR and other processes for many D2C brands. It generates the month, checks it against every rule, explains each gap and suggests who can fill it.

**Live app:** https://smart-roster-jvq4.onrender.com

**Sign in:** username `manager`. The password is in the submission email.

The free server sleeps when unused, so the first page can take about a minute to open. See [APPROACH.md](APPROACH.md) for the approach note.

## Try it in two minutes

1. **Overview** shows January 2027, already planned for 34 people and 22 brands.
2. **Changes** has leave requests waiting. Each one shows which brands lose cover if you approve it.
3. Approve **Priya Sharma**. She is the only person on GlowSkin, so **Conflicts** shows the gap and who could cover.
4. Click **Suggest a repair**, read the changes, then approve them.
5. Approve **Zoya Ansari**. The only evening reliever is away that day, so no fix exists. The app says so and explains why.
6. **Roster > Brand** shows cover for every process and day. Click any day to change it.

## Run it on your computer

Needs Python 3.11 or newer.

```
python -m venv .venv
.venv\Scripts\activate            # Mac or Linux: source .venv/bin/activate
pip install -r requirements.txt
flask --app wsgi init-demo        # tables, sample data and one roster
flask --app wsgi run
```

Open http://127.0.0.1:5000. Run the tests with `python -m pytest`.

Settings are environment variables, listed in `.env.example`. With none set, the app uses a local SQLite file and has no sign-in.

## How it is built

| Part | File | Job |
|---|---|---|
| Tables | `roster/models.py` | Employees, brands, processes, pods, rules, leave, rosters |
| Snapshot | `roster/engine/snapshot.py` | Loads one month into memory; answers "how many people does this brand need today?" |
| Scheduler | `roster/engine/solver.py` | Builds the month with Google OR-Tools CP-SAT |
| Checker | `roster/engine/checker.py` | Checks any roster against every rule, separately from the scheduler |
| Suggestions | `roster/engine/suggest.py` | Ranks who can fill a gap, or explains why nobody can |
| Saving | `roster/service.py` | Generate, repair, leave, publish, activity log |
| Pages | `roster/views.py`, `roster/setup_routes.py` | Flask routes |

Stack: Flask, SQLAlchemy, PostgreSQL (SQLite locally), OR-Tools, plain HTML, CSS and a little JavaScript.

### Rules

| Mandatory | Preference |
|---|---|
| Approved leave is respected | Weekly off on the preferred day |
| Weekly offs per Monday-Sunday week | Missed preferences shared fairly |
| No more than 6 working days in a row, also across months | No weekly off on a public holiday |
| Fixed weekly offs | Relievers used before other staff and pod leads |
| Minimum people per brand process per day | Backups from the same pod |
| Backup has the skill, the shift and enough free hours | |

If the mandatory rules cannot all be met, the scheduler returns the plan with the smallest gap and the checker lists it. It does not hide it, and it does not take away someone's weekly off to hide it. A roster with open mandatory issues can only be published with a written reason.

## Assumptions

- The unit that needs cover is a brand process, such as GlowSkin / Customer Support. Each has its own calendar, shift, daily hours and minimum staff.
- One person works one shift. Backups must be on the same shift.
- Everyone gets one weekly off per week by default. It can be set to 1-3 per person.
- Someone on leave for four or more days of a week does not also need a weekly off that week.
- Working on a public holiday earns a comp-off. The app counts them, but granting one is the manager's decision.
- Pending leave does not affect the roster until it is approved.
- When a roster covers the current month, past days are never changed by the scheduler.
- All people, brands and the holiday list are sample data and can be edited in Setup.

## Known limits

- One shared manager sign-in. No separate accounts for pod leads.
- No email or chat notifications.
- Hours are counted per day, not placed at exact times.

## How I think about it

**1. How did you model employees, brands, processes, pods and their relationships?**

A pod has a lead, employees and brands. A brand has one or more *brand processes*, such as GlowSkin / Customer Support, and each one has its own calendar, shift, hours and minimum staff. An assignment links an employee to a brand process, so one person can handle many and one process can have many people. Skills are stored separately, because someone can be trained for a process without handling it every day. That is how backups are found.

The main decision was to put the operating calendar on the brand process and the weekly off on the employee. A brand can run 365 days while its people still get their offs.

**2. How does the system generate a roster and decide whether it meets the constraints?**

The system first checks the weekly offs and working days working days of all the employees and then it checks the brands working days , process and shift and based and on those imformation it allocoates a employee a procees  after that these the system check if it meets all the constraints and if it does , it sucessfully generates a roster plan. and if theres even plan that cannot cover all the rules , the optimizer generates plan which a smallest gap.

A separate checker then tests the saved roster against every rule. It does not rely on the scheduler, so it also catches manual edits and rules that change later.

**3. How did you handle single-resource brands versus brands with several employees?**

Both use the same check. A single-resource brand needs a backup every time its employee is off, so the scheduler spreads those offs across the week to avoid too many on the same day. A brand with several people has a gap only when fewer remain than the minimum.

**4. What happens when someone who manages all processes for a brand is unavailable on a required day?**

Before the leave is approved , the system check wheter comapny would losee cover and what are the requirments for that specific process for a company and then it searches for an employee with same skill and then complete the task . if theres an emploeyee with same skills it suggest it and generate the updated plan and shows it to the manager.

**5. How does the system handle conflicting requirements or insufficient staffing?**

Mandatory rules come before preferences, so someone's preferred off day can move to keep a brand covered. If the mandatory rules cannot all be met, the app returns the plan with the smallest gap and explains why it could not be filled, for example "14 on another shift, 1 on leave". Publishing with open mandatory issues needs a written reason.

**6. What did you automate, what did you leave to people, and why?**

Planning the month, checking rules, finding backups and showing the effect of a leave are automated, because they are repetitive and easy to get wrong by hand. Approving leave, applying a repair and publishing stay with the manager. Those decisions affect people and clients, and the manager may know things the app does not, such as a brand agreeing to close for a day.

**7. What would you change if the team and brand count doubled?**

I would first measure how long the scheduler takes with the larger team. Then I would run it as a background job instead of inside a web request, plan each pod separately with shared relievers handled last, and give pod leads their own accounts.

**8. What would you improve first with one more week?**

Accounts for pod leads, so each lead can review their own pod before the operations manager publishes. After that, notifications to employees when a published roster changes. it would make clarity about which pod which be working on what and whether is there any issue before the roster changes are published

## AI tools

I built this with the help of Claude, which wrote most of the code, the tests and the first draft of this README from the assignment brief.
