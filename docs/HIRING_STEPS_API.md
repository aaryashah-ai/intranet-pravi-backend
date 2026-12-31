# Hiring steps

How a candidate moves through a job, from application to joining. This replaces the older stages.
The rules live in one file, `apps/recruitment/steps.py`: `NEXT` says what may follow what, `BY_HAND` what HR may
pick from a list. To add a step, change that file, `applications_step_check` in a new migration, and
`src/shared/lib/stages.ts` in the frontend.

All paths start with `/api/v1/recruitment`. Every write takes a `request_id` (UUID); repeating the same request is safe.

## Steps

| Stage | Step | Who acts | What moves it on |
|---|---|---|---|
| Application | `applied` | HR | `POST /reviews/assign-selected/` |
| Shortlisting | `shortlist_pending` | The manager it was sent to | `POST /reviews/{id}/decision/` |
| | `shortlisted` | Nobody | Leads straight on to `screening_pending`. It is only kept in the history |
| Screening | `screening_pending` | HR | `POST /applications/{id}/calls/` |
| | `screened` | HR | `POST /approvals/request/` |
| | `approval_pending` | The person asked to approve | `POST /applications/{id}/approval/` |
| Interviews and feedback, per round | `schedule_pending` | `interviews.schedule` | `POST /applications/{id}/interviews/` |
| | `scheduled` | Interviewer | Becomes `conducted` when the end time passes |
| | `conducted` | Interviewer or scheduler | `POST /interviews/{id}/confirm/` |
| | `feedback_pending` | Interviewer | `POST /interviews/{id}/feedback/`, or an approved skip |
| | `feedback_submitted` | HR | `POST /moves/` to `call_pending`, `schedule_pending` (next round), `on_hold` or `rejected` |
| Offer status | `call_pending` | HR | `POST /applications/{id}/offer-calls/` |
| | `called` | HR | `POST /applications/{id}/offer-email/` |
| | `offer_sent` | HR | `POST /applications/{id}/offer-answer/` |
| | `on_hold` | HR | `POST /moves/` to `call_pending`, `schedule_pending`, `rejected` or `withdrawn` |
| Candidate response | `accepted` | HR | `POST /applications/{id}/joining/` |
| | `offer_rejected`, `did_not_join` | | Final |
| Not selected | `rejected`, `withdrawn` | | `POST /moves/` to `back` returns them to `left_step` |

`conducted` is never stored: it is a scheduled interview whose end time has passed. There are at most six rounds,
and a round without its own feedback form uses the last one. A candidate can be marked `withdrawn` at any step
before the offer, except while an interview is booked: cancel it first.

## Moves

`POST /moves/` (`candidates.manage`) moves up to 500 people of one step together, all or none:
`{request_id, application_ids, from_step, round?, to, reason?}`. `from_step` and `round` are where the page showed them.
If somebody else moved one of them first the answer is 409 and nothing changes. `rejected` needs a reason.

## Interview approval

Round 1 can only be scheduled once the person HR picked has approved the candidate.

- `POST /approvals/request/` (`candidates.manage`): `{request_id, application_ids, approver_id}`. The approver is an active
  employee with `reviews.do`. Asking again while it is pending changes the approver. HR can also pick the approver while logging
  the screening call (`approver_id`, only with `proceed`).
- `POST /applications/{id}/approval/`: `{request_id, decision, reason?}`, only for the person asked. `approved` leads to
  `schedule_pending`, round 1. `declined` needs a reason and leads back to `screened`.

Rejecting or withdrawing the candidate also withdraws the pending approval. Approvers can open the candidate, without pay.

## Offer

All need `candidates.manage`.

- `POST /applications/{id}/offer-calls/`: `outcome` is `communicated`, `no_answer` (stays pending) or `declined`.
- `POST /applications/{id}/offer-email/`: `subject`, `body`, optional `template_id` of an `offer` template. It is queued like
  other emails, and can only be sent again after it `failed`.
- `POST /applications/{id}/offer-answer/`: `answer` is `accepted` or `rejected`, with optional `joining_on` or `reason`.
  Accepting sends nothing. HR starts the onboarding afterwards ([ONBOARDING_API.md](ONBOARDING_API.md)); `did_not_join` also stops it.
- `POST /applications/{id}/joining/`: `result` is `date` (plan a date), `joined` (today or earlier) or `did_not_join`.
  Someone who joined stays at `accepted` with `joined_at` set. `has_employee` says whether an employee account was made for them.

## Interview took place

`POST /interviews/{id}/confirm/`: `took_place`, and `reason` when it did not. Allowed after the end time, for the panel and
for `interviews.schedule`. Yes leads to feedback. No sends the candidate back to be scheduled again.

## Who has the candidate

Applications carry `holder_ids`: whoever has to act next. That is the reviewer, the approver or the interviewers (employee ids),
and at every other step the HR in charge of the job (a user id). It is empty when all of HR is.

## Job versions

`POST /jobs/{id}/versions/` (`jobs.manage`) opens the same job again, with its own postings and candidates.
Jobs carry `version_of` (empty on the first) and `version_no`. A job needs a hiring manager with `reviews.do` before it opens.
`hr_owner_id` is the user in HR who is in charge; when empty, the work goes to all of HR.
`opened_at` is the first day the job was open, `closed_at` is empty until it closes.

## To-do

`GET /todo/` lists the signed-in person's work, counted from the steps and never stored. There is one line per kind, job version,
step and round, with `count` and the longest waiting candidate. Interviews of today come first, then the longest waiting.

| Kinds | Who gets them |
|---|---|
| `applied`, `screening`, `callback`, `screened`, `decide`, `offer_call`, `offer_email`, `offer_email_failed`, `offer_answer`, `on_hold`, `joining`, `posting` | The HR in charge of the job |
| `onboarding_…` | The HR person who started the onboarding, see [ONBOARDING_API.md](ONBOARDING_API.md) |
| `shortlist` | The manager the resume was sent to |
| `approval` | The person asked to approve the interview |
| `schedule` | The HR in charge of the job, and others with `interviews.schedule` for every job |
| `interview`, `confirm`, `feedback` | The interviewers |
| `skip_request` | Super admins who were not in the interview |

## Migration 0027

Every candidate gets a step from their old stage. It also removes `interviews.schedule` from existing accounts that are not
super admins, and records each removal in the audit log. A super admin gives it back under IAM Permissions.
The way back is `0027_ats_steps_down.sql`.

## Migration 0028

Adds the `approval_pending` step and the `interview_approvals` table. Candidates who were already waiting to be scheduled stay
there and need no approval. The way back is `0028_interview_approval_down.sql`.

## Migration 0030

HR schedules interviews: `interviews.schedule` comes with the role again, and existing HR accounts get it, each recorded in the
audit log. People waiting at `shortlisted` move on to `screening_pending`. Jobs get `opened_at`, filled with the day they were
created. The way back is `0030_shortlisted_and_hr_scheduling_down.sql`; it does not move people or take permissions back.
