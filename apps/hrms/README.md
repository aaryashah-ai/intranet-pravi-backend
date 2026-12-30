# HRMS domain

This domain is planned for version 2. Keep parameterized SQL in `queries/` and leave, team, and
employee workflows in `services/` when that work starts. Put schema changes in the shared numbered
SQL migration chain; reuse shared infrastructure only where the behavior is truly common.

## Scheduled Leave Jobs (`Asia/Kolkata`)

All leave jobs are idempotent and safe to retry:

- **Escalation sweep** (every 15–30 minutes on working days):
  `python manage.py escalate_pending_leave`
- **Leave credit** (on the first of every month at `00:05 IST`; gives days only when a period of the chosen schedule starts):
  `python manage.py credit_leave --month YYYY-MM`, or `--period YYYY-Qn` for one period
- **Birthday and anniversary days** (daily): `python manage.py credit_special_days`
- **Year-end rollover** (Jan 1 at `00:01 IST` — runs closing-year expiry before Q1 credit):
  `python manage.py process_leave_year_end --year YYYY --with-q1`
