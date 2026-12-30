# HRMS domain

This domain is planned for version 2. Keep parameterized SQL in `queries/` and leave, team, and
employee workflows in `services/` when that work starts. Put schema changes in the shared numbered
SQL migration chain; reuse shared infrastructure only where the behavior is truly common.

## Scheduled Leave Jobs (`Asia/Kolkata`)

All leave jobs are idempotent and safe to retry:

- **Escalation sweep** (every 15–30 minutes on working days):
  `python manage.py escalate_pending_leave`
- **Leave credit** (daily at `00:06` and `09:06 IST`; gives the days of ordinary leave and of every added type when their credit day has
  come): `python manage.py credit_leave`, or `--period YYYY-Qn` for one period
- **Birthday and anniversary days** (daily): `python manage.py credit_special_days`
- **Year-end rollover** (Jan 1, every hour at minute 5; the closing year's expiry runs before the first credit):
  `python manage.py process_leave_year_end --year YYYY --with-q1`
