# Leave Management — Provisional Rules (To Be Confirmed)

> **Status:** Implemented with the recommended defaults below so development can proceed on `leavefeat`.
> **Action required:** Confirm or override each item before staging H1–H8 acceptance. Every rule is isolated in `apps/hrms/services/leave_rules.py` (or the noted service) so changing it later is localized.

| # | Topic | Provisional Default Used Now | Where Implemented | Status |
| --- | --- | --- | --- | --- |
| 1 | Mid-quarter joiners | Active employees (`joined_on <= quarter_end` and `left_on IS NULL OR >= quarter_start`) receive full `settings.leave_days_per_quarter` (7 days), no proration. | `apps/hrms/services/leave_rules.py` (`is_employee_eligible_for_period`) & `accrual.py` | **TO BE CONFIRMED** (open in PRD v2) |
| 2 | HR approval on manager absence/timeout (H4) | `leave.manage` can decide escalated requests (when manager is away or `escalate_after_days` elapsed). | `apps/hrms/services/leave_rules.py` (`can_decide_request`) | **TO BE CONFIRMED** (PRD v2 notes MJ confirmation pending) |
| 3 | Pending leave reservation & negative balance | Submission blocks if `requested_days > (available_balance - pending_days)`. Negative balance disallowed via requests (only `leave.manage` `correction` can make it negative). | `apps/hrms/services/requests.py` (Phase 2) | **TO BE CONFIRMED** |
| 4 | Half-day / partial-day leave | Whole working days only in v1 (`1.00, 2.00, ...`), using `Decimal` math so `0.5` can be enabled later without schema changes. | `apps/hrms/services/leave_rules.py` & `requests.py` (Phase 2) | **TO BE CONFIRMED** |
| 5 | Approved-leave cancellation | Applicant may cancel `approved` leave only before `from_day` (`from_day > today_ist`); `leave.manage` may cancel anytime. Reverses via positive `correction` entry linked to `request_id`. | `apps/hrms/services/leave_rules.py` (`can_cancel_request`) & `requests.py` (Phase 2) | **TO BE CONFIRMED** |
| 6 | Rejection & cancellation notes | `decision_note` mandatory on `reject`, optional on `cancel`. | `apps/hrms/services/approvals.py` & `requests.py` (Phase 2) | **TO BE CONFIRMED** |
| 7 | Manager absence definition | Manager is "away" if inactive (`is_active = false` / `left_on < today_ist`) OR has an `approved` leave covering `today_ist` (triggers immediate `escalated_at = now()` on submit). | `apps/hrms/services/escalation.py` (Phase 3) | **TO BE CONFIRMED** |
| 8 | Fallback when `manager_id IS NULL` | Route to `departments.head_id` (if active and `<> employee_id`), else first active `leave.manage` employee `<> employee_id` with immediate `escalated_at = now()`. | `apps/hrms/services/requests.py` (Phase 2) | **TO BE CONFIRMED** |
| 9 | Backdated leave requests | Allowed within the current open leave year up to 7 calendar days in the past (closed previous years require `leave.manage` correction). | `apps/hrms/services/requests.py` (Phase 2) | **TO BE CONFIRMED** |
| 10 | Holiday edits after submission | Existing `leave_requests.days` and posted `leave_taken` entries stay immutable; adjustments use manual `correction` or cancel/re-apply. | `apps/hrms/services/holidays.py` | **TO BE CONFIRMED** |
| 11 | Escalation notification recipients | Notify active `leave.manage` users + original manager + applicant (no private reasons in alerts). | `apps/hrms/services/notifications.py` (Phase 3) | **TO BE CONFIRMED** |
| 12 | Slack & email outbox payload | Transactional `email_outbox` rows (`channel IN ('email', 'slack')`, `to_email = recipient.email`, `application_id = NULL`, deterministic `dedupe_key`) once shared outbox contract is finalized. | `apps/hrms/services/notifications.py` (Phase 3) | **TO BE CONFIRMED** (pending shared outbox API) |
