# Phase 4: review, screening and historic intake

Backend scope: PRD R8-R10, R21-R24 and the related A2/A3/A7 settings at product
commit `4376fa6`. All application data access remains parameterized raw SQL.
Frontend code and external message delivery are separate work.

The steps, moves, offers and to-do list are described in [Hiring steps](HIRING_STEPS_API.md).

## Endpoints

Recruitment paths below start with `/api/v1/recruitment`. Every endpoint requires a
company Google session. Mutations require the Django CSRF cookie and `X-CSRFToken`.
The OpenAPI schema describes exact fields and response types.

| Method and path | Access / purpose |
|---|---|
| `GET /settings/recruitment/` | Super admin or `reviews.assign`; hours a reviewer has |
| `PATCH /settings/recruitment/` | Super admin only; change `review_hours` |
| `GET /review-jobs/` | `reviews.do`; paginated open-job options without internal candidate counts |
| `POST /reviews/assign-selected/` | `reviews.assign`; give up to 500 chosen applications to chosen reviewers: `request_id` and `shares`, each with `reviewer_id` and `application_ids`. 409 if one has moved past review |
| `GET /reviews/mine/` | `reviews.do`; own queue, `status=pending` by default; supports pagination |
| `POST /reviews/{id}/decision/` | `reviews.do` and own pending review; shortlist, decline or move job |
| `POST /moves/` | `candidates.manage`; move people between steps, see [Hiring steps](HIRING_STEPS_API.md) |
| `GET /applications/{id}/history/` | Existing application read scope; stage history, every job move and original job ID |
| `POST /applications/{id}/calls/` | HR role plus `calls.log`, `pay.view` and application access |
| `GET /applications/{id}/calls/` | `pay.view` plus existing application read scope; paginated call history |
| `GET /screening-calls/latest/` | `pay.view` plus existing application read scope; expected pay and notice period from the last call with everybody whose row in a list shows them, up to 500 a page |
| `GET /screening-callbacks/` | `pay.view`; scoped latest callbacks, through the end of today in Asia/Kolkata by default |
| `POST /imports/` | `candidates.manage`; CSV/XLSX preview or import with row-level reports |
| `POST /resume-zips/read/` | `candidates.manage`; suggest a name, email and phone number for each resume in a ZIP, saves nothing |
| `POST /resume-zips/` | `candidates.manage`; add the people HR has checked to one job, each with their resume |
| `GET /email-templates/` | `candidates.manage` sees active rejection, on-hold and offer templates; `templates.edit` also sees retired ones |
| `POST /email-templates/` | `templates.edit`; create rejection, on-hold or offer wording |
| `PATCH /email-templates/{id}/` | `templates.edit`; edit or retire wording, no hard delete |
| `POST /applications/{id}/rejection-email/` | `candidates.manage`; explicitly queue rejection email for a rejected application |
| `POST /applications/{id}/on-hold-email/` | `candidates.manage`; explicitly queue on-hold email for an application on hold |
| `GET /applications/{id}/emails/` | `candidates.manage`; paginated rejection, on-hold and offer messages (`kind`) with exact queued text and delivery status. Once `redacted_at` is set, retention has removed the recipient, subject and body: show "content removed" |

Shared portal notification routes are `GET /api/v1/notifications/?unread=true` and
`POST /api/v1/notifications/{id}/read/`. Only the signed-in recipient can list or mark
their notifications read. Reading is idempotent; another recipient's ID returns 404.
`POST /api/v1/notifications/read-all/` with `{newest_id}` marks that one and every earlier one read.
Lists use `{items,total,limit,offset}`, default 50 and maximum 100 unless stated otherwise.

## Assignment

New applications wait at `applied` until HR sends them to someone with `reviews.do`, normally the job's manager.
Only a super admin can change the time limit: 1 to 720 hours, default 24. Changing it does not rewrite existing due times.
Each application may appear once per request. If one has moved past review the answer is 409 and nothing is assigned.
Saving an application to its current reviewer does not reset its due time or send another alert. Reassignment withdraws
the old pending review, creates one new review and revokes the old reviewer's assignment-based access.
Historical done reviews remain readable by their reviewer through the existing scope.

## Decisions and history

Decision body: `request_id`, `decision` (`shortlist`, `not_shortlist`, `other_role`), optional
`reason`, and `suggested_job_id` only for `other_role`. Only the assigned reviewer holding
the power can decide; administrative powers do not decide somebody else's review.
Stale/withdrawn/done reviews return 409, except replay of the original successful request.

Decline moves to `rejected`. Shortlist moves to `shortlisted`.
Another-role decisions require a different open job in an active department. They move the
same application and shortlist it, append a job-move row, and preserve its original job.
If another application already occupies that candidate/job pair, return a generic 409
without exposing the other application's ID. HR resolves the conflict through its own
authorized candidate view. No merging of two applications occurs.

Every move is ordered by a monotonic database sequence, preserving order even if several
moves happen in one transaction. Stage history uses its existing identity sequence.
Leaving review withdraws its pending review. Bringing someone back returns them to the step they left.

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
`current_pay_variable` and `expected_pay_variable` optionally say how much of each total is
variable; the rest is fixed. They need the matching total and cannot be more than it. Null
means the split was not noted.

Only connected calls require `recommendation` (`proceed` or `reject`), moving to `screened` or `rejected`.
Only `call_back` requires a future timezone-aware `callback_at`; other outcomes must omit it. `no_answer` and `call_back`
leave the candidate at `screening_pending`; `not_interested` records `withdrawn`. Calls append; no editing/deletion API is exposed.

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

Imported candidates start at `applied` with channel `import`, no reviewer, and empty consent
time/version. Historical application timestamps cannot be inferred; applying/importing
time is the server import time. No false consent is invented. Deletion-review date uses
three years from import. A database/audit failure rolls back all successful rows in that
request. The original spreadsheet is not stored. Row reports can contain the supplied
email for HR to resolve duplicates, but audit/idempotency records retain no spreadsheet PII.

## Candidates from a ZIP of resumes

HR uploads one ZIP for one job, checks the list, and only then are people added. Nothing is stored between the two
requests, so the ZIP is sent twice.

1. `POST /resume-zips/read/`: multipart `job_id` and `file`. Answers `resumes`, one for each file, with `file` (its path in
   the ZIP), `full_name`, `email`, `phone`, `city`, `experience_years`, `notice_period_days`,
   `class_10`, `class_12`, `degree`, `masters`, `skills` (a list), `problem` (why it cannot be added, or null), `was_read` and `already_applied`.
   The details are guesses and can be empty. A scan or an old `.doc` file has `was_read` false, and HR types the details.
   `experience_years` counts full-time work only: internships, part-time, freelance and volunteer work are left out, and it is 0 when
   there is nothing else. A degree that stands under the name instead of under Education is found too.
2. `POST /resume-zips/`: multipart `job_id`, `request_id`, `channel` (`referral` or `import`), the same `file`, and `people`, a JSON list of `file`, `full_name`,
   `email`, optionally the other details above, and optional `referred_by` (an employee ID, of someone who works here, only for `referral`). Files that are not in
   the list are left out. Answers `added` and `already_applied`, the names of people who applied for this job before.

Limits: 25 MB, 50 resumes, 5 MB for each resume and 50 MB together when expanded. The resumes pass the same checks as on the
career page. ZIPs with a password are refused. All the people in the list are added, or nobody.

They start at `applied` with the chosen channel, no reviewer and no consent. Someone who is known from another job keeps the
details that are already stored. The text is read in a separate process with limits on time (20 seconds for the whole ZIP)
and memory. Audit and idempotency records hold no names, emails or file names.

## Candidate email templates and explicit email queueing

Template keys are `candidate_rejection`, `candidate_on_hold` or `offer`, optionally with `_<suffix>`. Body is plain
text with markdown for bold, italic, `<u>` and lists. Variables are written `{{joining_date}}`: small letters, numbers and `_`.
`candidate_name`, `first_name`, `job_title`, `department`, `job_location` and `sender_name` are filled in for each candidate. Any other name
is one that HR fills in while sending: pass `values`, for example `{"joining_date": "4 January 2027"}`, or it returns 400 with the names that
are missing. No other data of the candidate is ever looked up. Other braces are rejected. Subjects cannot
contain CR/LF, including after placeholder substitution. One rejection and one
on-hold template come with the system (migration `0031`), in the wording HR approved. `updated_by` is null until someone
edits them. Offer wording has to be written first.

Request rejection email with `{request_id, template_id}`. Nothing sends or queues a
rejection merely because a review, call or move rejects an application.
The explicit operation snapshots recipient, final subject/body, template ID and actual
requesting user into the outbox. Later template edits never rewrite the snapshot.
The on-hold email works the same way through `on-hold-email/`: only while the application is on hold, with an on-hold
template, and once each time somebody is put on hold.

One outbox message is allowed per rejection stage event, even when two people click with
different request IDs. Another rejection episode after reconsideration permits another
manual message. Retrying a failed transport must reuse the same outbox row in the later
worker. The API returns 202 and `status=queued`; this does not mean delivered. History
shows exact text and status, attempts and sent time without exposing it to reviewers.

## Idempotency, reminders and shared messaging

Assignment, decisions, calls, moves, committed imports and rejection requests
require a client-generated request UUID. Retry the identical body with that UUID. Reusing
it with different data returns 409. Checks are scoped to actor and operation; current
permissions and ownership are still checked on replay. Structural outcomes are persisted
with an HMAC of the input, not raw call/pay/import content. Secret-key rotation can cause
old request replays to return 409; it does not repeat the mutation.

Run periodically (for example every minute):

```powershell
.\.venv\Scripts\python.exe manage.py remind_overdue_reviews --limit 100
```

The command queues one overdue event for each pending review that is still at `shortlist_pending`,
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
