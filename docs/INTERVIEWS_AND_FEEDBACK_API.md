# Interviews and feedback (Phase 5)

Product baseline: `4376fa6`, PRD R11–R20 and A3. Backend only. All routes below
are under `/api/v1/recruitment/`, use the shared company Google session, and
require CSRF on writes. SQL migration `0006_interviews` follows 0005.

The steps around an interview are described in [Hiring steps](HIRING_STEPS_API.md).

## Policy confirmed by the owner

Every feedback skip requires a super admin decision. `skip_needs_approval=false`
never enables automatic approval. Migration 0006 resets the legacy setting to true;
the API does not expose a way to disable approval. A super admin cannot decide a
request they made or excuse a panel on which they sit. Another super admin must act.
Feedback is required for every panel containing a non-super-admin interviewer.
A panel made up entirely of super admins has optional feedback. The legacy global
`feedback_required` setting cannot bypass these rules through this API.

## Configuration and form snapshots

- `GET /settings/interviews/`: scheduling, forms editing or interviewing power,
  or super admin. Returns ordered rounds and the Kolkata reminder time.
- `PUT /settings/interviews/`: super admin only. Body: `rounds` (one to six,
  each with `name` and `questions`) and `reminder_time` (`HH:MM`, Asia/Kolkata).
- `PUT /interview-rounds/{position}/questions/`: `forms.edit`. Body:
  `{"questions": [...]}`; does not rename a round or change the number of rounds.
- `GET /jobs/{id}/feedback-forms/`: `forms.edit`. The form of every round of that job. `own` is true when the job has its
  own questions for the round, otherwise it uses the standard form above.
- `PUT /jobs/{id}/feedback-forms/{position}/`: `forms.edit`. Body: `{"questions": [...]}`. Only this job changes.
- `DELETE /jobs/{id}/feedback-forms/{position}/`: `forms.edit`. Back to the standard form.
  A new version of a job starts with the forms of the version it was opened from.
- Each question has a UUID `id`, `label`, and `kind`: `agreement`, `rating`, `yes_no`, or `written`.
  A `yes_no` answer is `true` or `false`. The `result` of feedback is `cleared`, `rejected` or `clarified` (not sure).
  Up to 50 questions per round; IDs are unique within that round. Ratings use 1–5.

No guessed production feedback form is seeded. Configure the approved questions.
The interview saves its round name, questions, provider and required-feedback rule
at booking. Subsequent configuration changes never rewrite those snapshots or
previous answers. All saved questions require an answer when feedback is submitted.

## Schedule, read, move and cancel

- `POST /applications/{id}/interviews/` (`interviews.schedule`, 201):
  `request_id`, `round`, `panel_ids` (one or two employee IDs), `starts_at`, `ends_at`. Optional `feedback_needed` (default true): with false nobody is asked for feedback on this round.
- `GET /applications/{id}/interviews/`: schedulers see the application's interview
  history; interviewers see their own assigned panels only.
- `GET /interviews/`: what lists show about the booked rounds of everybody who is at an interview step or on hold,
  up to 500 a page: times, panel, `result`, `confidential`, the latest `skip` request and, for `feedback.confidential`, `access`
  requests. Schedulers and HR see every round, interviewers their own. `result` and `confidential` are null for feedback
  the person may not read, by the same rule as `GET /interviews/{id}/feedback/`. It has nobody's answers, and
  `form_snapshot` only for the interviewer who still has to fill it in. It is not recorded as opening a candidate.
- `GET /interviews/{id}/`: scheduler or assigned panel member with `interviews.take`.
- `POST /interviews/{id}/reschedule/`: scheduler, or HR with `candidates.manage`; `request_id`, `expected_revision`,
  new `starts_at`/`ends_at`, nonblank `reason`. Optional `panel_ids` replaces the interviewers; left out, they stay. Optional `feedback_needed` changes whether feedback is asked for.
  People taken off are notified, and the meeting provider does not change.
- `POST /interviews/{id}/cancel/`: scheduler; `request_id`, `expected_revision`, `reason`. The candidate waits to be scheduled again.
- `POST /interviews/{id}/confirm/`: panel or scheduler, after the end time; `request_id`, `took_place`, `reason` when it did not.

Times require an explicit timezone offset and are stored at millisecond precision to
match API serialization, so adjacent appointments can use a returned end time exactly.
They must start in the future, and last at most
12 hours. Panel members must be current active employees with `interviews.take`.
Overlapping scheduled interviews for the same panel member return 409. Adjacent
appointments are allowed. Panel order chooses the first member's saved meeting-provider
preference; mixed preferences do not create multiple meetings.

Only candidates at `schedule_pending` can be scheduled, for the round they wait for. Only super admins have
`interviews.schedule` by default. A round without its own form uses the last one that was set up.
A submitted negative result
does not automatically reject the candidate or prevent HR making the next hiring decision.
An interview with submitted feedback cannot be moved or cancelled. Excusing feedback
does not prevent moving or cancelling its appointment. Later scheduled
rounds must be cancelled before moving or cancelling an earlier one. A cancelled round
can be booked again as a new interview, retaining the original cancellation history.

Rescheduling keeps the same interview and provider event IDs, increments `revision`,
and appends old/new times, actor, action and reason to `interview_changes`. A stale
`expected_revision` returns 409. The response includes history but excludes provider
event identifiers. All mutations use the shared people/account lock and a transaction.

### Integration boundary

`integration_status=pending` means the local booking is saved but its latest change has not
reached the calendar yet; a null `meeting_link` means there is no link to show. After a move,
the existing link stays visible while pending. `synced` means the Google event, invitations
and any Meet/Zoom link match the current `revision`. `failed` means HR must act: `sync_error`
holds a fixed code, and `POST /interviews/{id}/retry-sync/` (`interviews.schedule`, no body)
queues it again. See [setup and operation](INTERVIEW_CALENDAR.md).

## Feedback and confidentiality

- `POST /interviews/{id}/feedback/` (201): assigned interviewer only, after it was confirmed
  that the interview took place; `request_id`, `answers` (`question_id`, typed `value`), nonblank `note`,
  `result` (`cleared` or `rejected`), optional `confidential` (default false).
- Either member submits the single shared form. The second submission returns 409.
  Answers must match the saved questions exactly, with no duplicates or extra questions.
  Submitted answers, note and result have no edit or delete endpoint.
- `GET /interviews/{id}/feedback/`: the panel, super admin and `feedback.confidential`
  holders can read confidential feedback. Other schedulers, relevant managers and
  later assigned interviewers can read nonconfidential feedback. Earlier interviewers
  do not automatically see a later round's feedback. Unauthorized reads return 404.
- `PATCH /interviews/{id}/feedback/confidential/`: panel, super admin or
  `feedback.confidential`; body `{"confidential": true}` (or false).

Relevant manager means the job's named hiring manager or the reporting manager of
an assigned panel member on this application. This is a relationship, never a user role.
The relationship is checked again on reads; stale grants do not bypass its removal.

- `POST /interviews/{id}/feedback/access-request/`: a relevant manager requests access.
- `GET /interviews/{id}/feedback/access/`: `feedback.confidential` lists requests/grants.
- `PUT /interviews/{id}/feedback/access/`: `feedback.confidential`; `manager_id` and
  `status` (`granted`, `declined`, `withdrawn`). Withdrawal takes effect immediately.

HR/admin start with the confidential power through existing defaults. Revoking that
power takes effect on the next request. Neither pay nor screening notes appear in
interview/feedback outputs, notifications or audit payloads.

## Feedback skips

- `POST /interviews/{id}/skips/` (201): panel; `request_id`, `reason`.
- `GET /interviews/{id}/skips/`: panel or scheduler, for the interview's request history.
- `GET /feedback-skips/pending/`: super admin; actionable requests only, with `limit`
  (1–100, default 100) and `offset` (default 0).
- `POST /feedback-skips/{id}/decision/`: super admin; `request_id`, `approve`, `reason`.
  Both request and decision reasons are retained separately.
- `POST /interviews/{id}/excuse/`: super admin; `request_id`, `reason`, before or after
  the interview, subject to the self-excusal restriction above.

Declining allows a new request. A pending request does not stop an interviewer submitting
feedback; submission makes that request nonactionable and removes it from the pending
queue, without pretending a super admin decided it. The original request stays in history.
Approved/excused feedback unlocks later rounds and suppresses reminders for both panel
members. Submitted feedback cannot subsequently be excused.

## Additional answers

- `POST /interviews/{id}/feedback/questions/` (201): `forms.edit` and access to the
  feedback; `request_id`, `question` using the same question schema. As with question
  editing, HR/admin/super admin defaults grant the power; it can be delegated.
- `POST /feedback-questions/{id}/answer/`: panel; `request_id`, typed `value`.

The request snapshots its question. The additional answer records its author and time
separately in `feedback_questions_extra`; the original form and feedback never change.
Either panel member may answer once. New questions also join the current round's
configuration for future bookings. Conflicting reuse of a question ID is rejected.
An already retired round can still receive a historical additional-answer request.

## Daily reminders and hiring decisions

`python manage.py remind_missing_feedback` queues one digest per eligible interviewer
per Kolkata working date, after the configured time. Schedule it every minute in Phase 6.
Weekends and shared holidays are excluded. It lists all overdue missing forms for that
person; a two-person panel appears in both digests. It skips optional, submitted, excused,
cancelled, held and terminal applications. It does not queue empty digests. A unique
outbox key prevents duplicate daily emails across retries/workers. Transport workers
must recheck current missing feedback, user eligibility and dates before delivery;
queued messages must not produce stale reminders after submission or excusal.

The same command tells others when feedback is still missing some hours after an interview ended. A super admin sets the hours
with `PATCH /settings/recruitment/`; `null` sends nothing:

| Setting | Who is told | Starts at |
|---|---|---|
| `feedback_manager_hours` | The job's hiring manager | 12 |
| `feedback_hr_hours` | The job's HR owner | off |
| `feedback_admin_hours` | The super admin, with the other super admins and the admins who may manage candidates in copy | 24 |

If there are several super admins, the oldest account is the main reader. Each email goes out on working days after the reminder
time, lists everything that became overdue, and names each interview once to each reader (`manager_alerted_at`,
`hr_alerted_at`, `feedback_alerted_at`).

The decision after feedback is a move or an offer: see [Hiring steps](HIRING_STEPS_API.md). Rejection does not
automatically send a rejection email.

## Retries, migrations and verification

For command endpoints that declare `request_id`, values are UUIDs scoped to actor and operation. Identical successful
retries do not duplicate mutations; changed content under the same key returns 409.
Permissions and ownership are refreshed before replay. Command receipts contain IDs
and statuses; they never store submitted feedback or skip reasons. Audit payloads contain
identifiers and structural metadata only. Full private scheduling/feedback history stays
in the associated business tables, subject to the eventual candidate retention policy.
Configuration, form editing, confidentiality and access setters use their PUT/PATCH
payloads without command receipts; they set the desired state and record the mutation.

Migration 0006 adds snapshots, revisions, integration status, scheduling history, decision
reasons and separate additional answers. Rollback refuses to discard scheduling or
additional-answer history. Coordinate migration 0007 onward with the leave developer.
Tests use synthetic data and an isolated PostgreSQL database, including real concurrent
booking, rescheduling and submission workers. See DEVELOPMENT_PLAN.md for the verified
test checkpoint. Staging and external provider acceptance remain required in Phase 6.
