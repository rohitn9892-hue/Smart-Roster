# Approach note

**The problem.** Most brands depend on one person, but some brands need cover 365 days a year. That person still needs a weekly off, so every such brand needs a backup each week. One person's off therefore affects several brands, which is why a calendar or spreadsheet is not enough.

**The solution.** Smart Roster plans the month, checks it, explains each gap and suggests who can fill it. The manager approves every important change.

**Architecture.** A Flask web app with a PostgreSQL database. The planning code works on an in-memory copy of the month and has three parts:

- **Scheduler:** Google OR-Tools CP-SAT finds the best plan within the rules.
- **Checker:** tests any roster against every rule, separately from the scheduler.
- **Suggestions:** ranks people who can fill a gap, or says why nobody can.

**Key decisions**

1. *Rules belong to a brand process, not a brand.* Support can run every day while another process of the same brand closes on Sundays.
2. *An optimiser instead of an AI model.* A roster has strict rules that can be checked exactly, and an optimiser applies them reliably.
3. *Mandatory rules and preferences are separate.* Coverage comes before a preferred off day, but never removes someone's weekly off without reporting it.
4. *Repairs are small.* When something changes, only the affected weeks are reopened.
5. *Gaps are shown, not hidden.* If no valid plan exists, the manager sees the smallest gap and the reason.

**Trade-offs.** There is one shared manager sign-in, hours are counted per day rather than placed at exact times, and notifications are left out. I put reliable scheduling and clear conflicts first.
