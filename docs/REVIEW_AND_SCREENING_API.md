# Phase 4: review, screening and historic intake

Backend scope: PRD R8-R10, R21-R24 and the related A2/A3/A7 settings at product
commit `4376fa6`. All application data access remains parameterized raw SQL.
Frontend code and external message delivery are separate work.

## Endpoints

Recruitment paths below start with `/api/v1/recruitment`. Every endpoint requires a
company Google session. Mutations require the Django CSRF cookie and `X-CSRFToken`.
The OpenAPI schema describes exact fields and response types.

| Method and path | Access / purpose |
|---|---|
| `GET /settings/recruitment/` | Super admin or `reviews.assign`; main/helper IDs, review hours, screening switch |
| `PATCH /settings/recruitment/` | Super admin only; change those settings |
| `GET /review-jobs/` | `reviews.do`; paginated open-job options without internal candidate counts |
| `GET /reviews/pool/?job_id={id}` | `reviews.assign`; complete applied/in-review assignment snapshot, IDs and assignment metadata only |
| `POST /reviews/assign/` | `reviews.assign`; atomically split the complete current job pool between configured main/helper |
| `GET /reviews/mine/` | `reviews.do`; own queue, `status=pending` by default; supports pagination |
| `POST /reviews/{id}/decision/` | `reviews.do` and own pending review; shortlist, decline or move job |
| `POST /applications/{id}/stage/` | `candidates.manage`; hold, reject, withdraw or send back to applied through allowed transitions |
| `GET /applications/{id}/history/` | Existing application read scope; stage history, every job move and original job ID |
| `POST /applications/{id}/calls/` | HR role plus `calls.log`, `pay.view` and application access |
| `GET /applications/{id}/calls/` | `pay.view` plus existing application read scope; paginated call history |
| `GET /screening-callbacks/` | `pay.view`; scoped latest callbacks, through the end of today in Asia/Kolkata by default |
| `POST /imports/` | `candidates.manage`; CSV/XLSX preview or import with row-level reports |
| `GET /email-templates/` | `candidates.manage` sees active rejection and on-hold templates; `templates.edit` also sees retired ones |
| `POST /email-templates/` | `templates.edit`; create rejection or on-hold wording |
| `PATCH /email-templates/{id}/` | `templates.edit`; edit or retire wording, no hard delete |
| `POST /applications/{id}/rejection-email/` | `candidates.manage`; explicitly queue rejection email for a rejected application |
| `POST /applications/{id}/on-hold-email/` | `candidates.manage`; explicitly queue on-hold email for an application on hold |
| `GET /applications/{id}/emails/` | `candidates.manage`; paginated candidate messages (`kind` is `rejection` or `on_hold`) with exact queued text and delivery status. Once `redacted_at` is set, retention has removed the recipient, subject and body: show "content removed" |

Shared portal notification routes are `GET /api/v1/notifications/?unread=true` and
`POST /api/v1/notifications/{id}/read/`. Only the signed-in recipient can list or mark
their notifications read. Reading is idempotent; another recipient's ID returns 404.
Lists use `{items,total,limit,offset}`, default 50 and maximum 100 unless stated otherwise.
The assignment snapshot is intentionally complete, so the server can verify the split.
Split batches allow at most 500 applications per reviewer; larger pools require a later
bulk-assignment design and must not be silently partially assigned.

## Reviewer configuration and assignment

Only a super admin can edit workflow settings, independently of delegated powers. Both
reviewers must be current active employees with a current explicit `reviews.do` grant.
They must differ; a helper requires a main reviewer. Hours range from 1 to 720, default
24. Changing hours or reviewers does not rewrite existing assignments or due times.

Example settings patch:

```json
{
  "main_reviewer_id": "REPLACE_WITH_EMPLOYEE_UUID",
  "helper_reviewer_id": null,
  "review_hours": 24,
  "screening_call": true
}
```

New public applications are assigned transactionally to the eligible configured main
reviewer. They move from Applied to In review and get an assignment notification and
queued email. Automatic assignments have no staff `assigned_by`; no account is impersonated.
Repeated public submissions do not create another assignment. If the main reviewer is
unset, inactive, no longer employed or has lost the power, intake still succeeds as Applied
and remains in the assignment pool. HR must correct configuration and assign that backlog.
Previously applied Phase 3 records are not silently reassigned by migration.

Example split:

```json
{
  "request_id": "NEW_UUID_FOR_THIS_SAVE",
  "job_id": "REPLACE_WITH_JOB_UUID",
  "main_application_ids": ["APPLICATION_UUID_1"],
  "helper_application_ids": ["APPLICATION_UUID_2"]
}
```

The two lists must contain each application in the current job pool exactly once. A missing,
extra, already-decided or newly-arrived application returns 409 and requires refreshing
the snapshot. Duplicate IDs return 400. Saving an application to its current reviewer
does not reset its due time or send another alert. Reassignment withdraws the old pending
review, creates one new review and revokes the old reviewer's assignment-based access.
Historical done reviews remain readable by their reviewer through the existing scope.

## Decisions and history

Decision body: `request_id`, `decision` (`shortlist`, `not_shortlist`, `other_role`), optional
`reason`, and `suggested_job_id` only for `other_role`. Only the assigned reviewer holding
the power can decide; administrative powers do not decide somebody else's review.
Stale/withdrawn/done reviews return 409, except replay of the original successful request.

Decline moves to Rejected. Shortlist moves to Shortlisted. If screening is switched off,
the service records Shortlisted and then Interviewing; interview booking comes in Phase 5.
Another-role decisions require a different open job in an active department. They move the
same application and shortlist it, append a job-move row, and preserve its original job.
If another application already occupies that candidate/job pair, return a generic 409
without exposing the other application's ID. HR resolves the conflict through its own
authorized candidate view. No merging of two applications occurs.

Every move is ordered by a monotonic database sequence, preserving order even if several
moves happen in one transaction. Stage history uses its existing identity sequence.
Manual stage changes require a reason and follow the schema's transition map. This phase
exposes hold/reject/withdraw/reopen paths for pre-interview records. It cannot jump directly
to Screened, Offer or Hired. Interviewing/Offer/Hired records require their later workflow;
manual changes to those records return 409. Leaving review withdraws its pending review.
Reopening through Applied uses the configured main reviewer when eligible.

Comments and stage reasons are candidate-scoped records. Keep pay and private call notes
out of them. Permanent audits contain IDs, decisions/stages and changed field names only.

## Screening calls and callbacks

Only actual HR accounts can log calls, even if someone grants `calls.log` to an admin or
super admin in raw database data. Logging also needs `pay.view` and application access.
Reading calls needs `pay.view` and candidate scope; role names do not bypass that power.
Existing candidate/reviewer/interviewer response schemas never embed call or pay fields.

Required: `request_id`, `outcome`. Optional fields: experience_years, current_pay,
expected_pay, notice_period_days, can_join_from, city, willing_to_relocate, work_mode,
other_offers, reason_for_moving, notes. Numeric pay fields use the schema's nonnegative
integer units; UI/product must label the agreed currency/period consistently.

Only connected calls require `recommendation` (`proceed`, `hold`, `reject`), moving to
Screened, On hold or Rejected. Only `call_back` requires a future timezone-aware
`callback_at`; other outcomes must omit it. `no_answer` leaves Shortlisted unchanged;
`not_interested` records Withdrawn. Screening must be enabled and the application must
currently be Shortlisted. Calls append; no editing/deletion API is exposed.

Callbacks list the most recent call per scoped application, so a newer call supersedes
an older callback. It includes overdue callbacks and today's callbacks in Asia/Kolkata.
`through` can supply a different timezone-aware cutoff. Terminal/moved stages are excluded.

## Spreadsheet import

Submit multipart `job_id`, `request_id`, optional `dry_run` (default true) and one `file`.
Supported files are UTF-8 CSV, including BOM, or XLSX with one worksheet. Export legacy
XLS to one of those formats. Limits: 2 MiB file, 3 MiB request, 500 candidate rows and
the supported columns. XLSX packages have bounded expansion; formulas and macros are
refused. The parser uses openpyxl read-only mode and defusedxml and never executes cells.
Implementation follows [openpyxl's read-only API](https://openpyxl.readthedocs.io/en/stable/optimized.html)
and [its XML security guidance](https://openpyxl.readthedocs.io/en/stable/).

Headers: required `full_name,email`; optional `phone,city,experience_years,notice_period_days,
class_10,class_12,degree,masters`. Unsupported/duplicate headers fail the file. Blank rows
are skipped. Preview reports ready/duplicate/invalid rows without writing business data.
Commit imports valid new rows and reports invalid rows or existing case-insensitive email
matches rather than overwriting them. Repeated emails in the same file are duplicates.

Imported candidates start On hold with channel `import`, no reviewer, and empty consent
time/version. Historical application timestamps cannot be inferred; applying/importing
time is the server import time. No false consent is invented. Deletion-review date uses
three years from import. A database/audit failure rolls back all successful rows in that
request. The original spreadsheet is not stored. Row reports can contain the supplied
email for HR to resolve duplicates, but audit/idempotency records retain no spreadsheet PII.

## Candidate email templates and explicit email queueing

Template keys are `candidate_rejection` or `candidate_on_hold`, optionally followed by
`_<suffix>`. Body is plain
text; the only placeholders are `{{candidate_name}}` and `{{job_title}}`, with optional
whitespace. Unknown placeholders and template expressions are rejected. Subjects cannot
contain CR/LF, including after placeholder substitution. One template of each kind ships
with the system (migration `0014_default_email_templates`); `updated_by` is null until
someone edits it.

Request rejection email with `{request_id, template_id}`. Nothing sends or queues a
rejection merely because a review, call or manual stage change rejects an application.
The explicit operation snapshots recipient, final subject/body, template ID and actual
requesting user into the outbox. Later template edits never rewrite the snapshot.
The on-hold email works the same way through `on-hold-email/`, only while the application
is on hold and only with an on-hold template.

One outbox message is allowed per rejection stage event, even when two people click with
different request IDs. Another rejection episode after reconsideration permits another
manual message. Retrying a failed transport must reuse the same outbox row in the later
worker. The API returns 202 and `status=queued`; this does not mean delivered. History
shows exact text and status, attempts and sent time without exposing it to reviewers.

## Idempotency, reminders and shared messaging

Assignment, decisions, calls, manual stage changes, committed imports and rejection requests
require a client-generated request UUID. Retry the identical body with that UUID. Reusing
it with different data returns 409. Checks are scoped to actor and operation; current
permissions and ownership are still checked on replay. Structural outcomes are persisted
with an HMAC of the input, not raw call/pay/import content. Secret-key rotation can cause
old request replays to return 409; it does not repeat the mutation.

Run periodically (for example every minute):

```powershell
.\.venv\Scripts\python.exe manage.py remind_overdue_reviews --limit 100
```

The command queues one overdue event for each pending review that is still In review,
then stamps `reminded_at` in the same transaction. It notifies the eligible reviewer and
active staff holding `reviews.assign` (the HR administration power), deduplicating a person
who is both. It does not queue after decision, withdrawal or leaving review. Retries and
concurrent workers do not duplicate portal entries or queued emails. If no eligible
recipient exists, the reminder remains unconsumed for a later run after access is restored.

Shared helpers are `apps.common.queries.messaging.enqueue/notify` and
`apps.common.services.messaging.staff_alert`. Call them inside the workflow transaction,
use stable unique dedupe keys and keep alerts free of call notes, pay, feedback and resume
text. Outbox rows carry application/review IDs for the delivery worker to recheck stale
events before sending. Do not send external messages from a transaction. SMTP/Slack
workers, retries/provider idempotency and obsolete-message suppression are Phase 6.
This phase provides durable email queueing and portal notifications, not live delivery.

## Migration and acceptance

Local verification: the full backend suite passed 284 tests with 98.89% coverage across
the checked modules. This includes assignment ownership and stale-pool failures, call/pay
privacy, current-role checks after lock acquisition, idempotent requests and simultaneous
decisions/calls/rejection queueing/reminders. Import tests use synthetic CSV/XLSX files,
malformed packages, invalid text and audit-failure rollback. Migration reverse/reapply and
automatic-history rollback guards are covered. Django checks and OpenAPI contracts passed.

Install updated requirements and apply `0005_review_and_screening`. It adds structural
command receipts, a notification dedupe key, reliable job-move ordering, a latest-call
index, and nullable `reviews.assigned_by` for automatic actions. Older data is preserved.
Do not edit applied migrations. Coordinate migration 0006 onward with the leave developer.
Reverse migration refuses to discard the semantics of existing automatic assignments;
use a reviewed forward data migration for populated environments.

All mutation paths share the established graph advisory lock before row locks. That lock
serializes assignments, decisions, account power changes and organizational retirement.
Phase 4 mutations reload the actor's active state, role and explicit powers after acquiring
that lock, preventing an old authenticated request from using privileges revoked while it waited.
Keep the lock order when adding Phase 5 workflows. No API can set its own actor or deciding
user, and no real email/Slack send occurs in local automated tests.

Staging acceptance still needs real company sign-in, configured reviewers, approved
rejection wording, the career form's bot/consent settings, frontend integration and later
message delivery. Passing local tests is not a claim that those integrations are live.
