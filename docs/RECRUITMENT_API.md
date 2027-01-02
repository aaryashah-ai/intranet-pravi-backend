# Phase 3: jobs and candidate intake

Backend scope: PRD R3, R4, R5 and R7 at product commit `4376fa6`.
Routes and schemas live in `apps/recruitment/api/`, parameterized SQL in `queries/`,
and workflow, document inspection and abuse protection in `services/`.
The frontend repository is unchanged. OpenAPI is available through `/api/v1/openapi.json`.

## Staff API

All paths in this section start with `/api/v1/recruitment`. Google sessions are required.
Writes also require the CSRF cookie and `X-CSRFToken`, obtained from `/accounts/csrf/`.

| Method and path | Contract |
|---|---|
| `GET /jobs/` | `jobs.manage`; list with candidate counts; filters `status`, `department_id`, `search` |
| `POST /jobs/` | `jobs.manage`; create job and exactly three platform channels atomically |
| `GET /jobs/{id}/` | `jobs.manage`; read job and candidate count, including retired department links |
| `PATCH /jobs/{id}/` | `jobs.manage`; edit job, open, pause, close or reopen |
| `POST /jobs/{id}/versions/` | `jobs.manage`; open the same job again as a new version |
| `GET /todo/` | Work of the signed-in person, see [Hiring steps](HIRING_STEPS_API.md) |
| `GET /jobs/{id}/channels/` | `jobs.manage`; platform status, unique tracking code, relative application path |
| `GET /channels/` | `jobs.read`; the same for every job in one request, with `job_id` |
| `PATCH /jobs/{id}/channels/{platform}/` | `jobs.manage`; update posting status and optional HTTP(S) posting URL |
| `GET /channels/to-post/` | `jobs.manage`; platforms not posted yet, for open jobs in active departments |
| `GET /applications/` | All records with `candidates.manage`, otherwise only assigned records with the applicable participation power |
| `GET /applications/{id}/` | Scoped application detail, qualifications, consent and resume metadata |
| `GET /resumes/{id}/content/` | Same application scope; private PDF preview or Word download; `download=true` forces attachment |

When a super admin opens a candidate's profile, resume, screening calls or feedback, a
`candidate.opened` audit event records who, which application and which view. Lists are not logged.

### Home page counts

`GET /api/v1/pending-work/` works for any signed-in user. A count is `null` when the person does not
do that work, so leave it off the page.

| Count | Who gets it | What it counts |
|---|---|---|
| `reviews` | `reviews.do` | Own pending reviews, as in `/reviews/mine/` |
| `calls` | HR accounts with `calls.log` and `pay.view` | Candidates at `screening_pending`, except those who asked for a call back |
| `callbacks` | Same as `calls` | Call backs due by the end of today, as in `/screening-callbacks/` |
| `feedback` | `interviews.take` | Own finished interviews with missing feedback, as in the daily email |
| `feedback_skips` | Super admin | Skip requests waiting, as in `/feedback-skips/pending/` |
| `channels_to_post` | `jobs.manage` | Platforms to post, as in `/channels/to-post/` |

Lists return `{items, total, limit, offset}` with limit 50 by default, maximum 100.
Application filters are `search` (part of a name, or a complete email address, because email is encrypted), `job_id`, `department_id`, `step`, `channel`.
Filtering and pagination preserve the authorization predicate. Applications, rather than
distinct people, are listed: one candidate can have an application for several jobs.
UI filter persistence is the frontend developer's responsibility.

Example job creation:

```json
{
  "slug": "backend-engineer",
  "title": "Backend Engineer",
  "department_id": "REPLACE_WITH_DEPARTMENT_UUID",
  "location": "Ahmedabad",
  "description": "Job description with **bold**, *italic*, <u>underline</u> and lists.",
  "status": "draft"
}
```

`hiring_manager_id` is the manager who shortlists. A draft can leave it out; opening the job requires one with `reviews.do`.
`hr_owner_id` is the user in HR who is in charge; when empty, the work goes to all of HR. Slugs are immutable through
the API to preserve existing links. Names and URLs are data; render them as text, never as HTML.

**Job descriptions on a website.** The editor saves formatting as markdown, which only the staff API returns. The public
`/api/v1/careers/jobs/` endpoints give it ready to use, so no signs such as `**` ever show:

- `description_html`: with formatting. It holds only `p`, `br`, `strong`, `em`, `u`, `h3`, `ul`, `ol` and `li`, without
  attributes or links, and everything else is escaped. Put it in the page as HTML.
- `description`: the same as plain text, with `•` for bullets. Keep its line breaks, for example with `white-space: pre-line`.

New jobs and department changes require an active department. Opening a job or publishing
a channel also checks that department. Closing sets `closed_at`; reopening clears it.
Closed, paused and draft jobs cannot accept applications. Retiring a department hides its
jobs publicly and stops intake while retaining internal history. No hard-delete API exists.

Platforms are `career_page`, `linkedin`, `indeed`. Channel statuses are `to_post`, `live`,
`closed`. Each platform has a cryptographically random, stable tracking code. Set a job
to `open`, then mark the desired channel `live`. Publication records the initial posting
actor and time. Changing a status records an audit event. Repeating a no-op does not.
These are manual posting records and tracking links; this phase does not publish to external
job boards. `application_path` is a frontend route contract `/careers/{slug}?tracking_code=...`;
the frontend owner must implement it and forward the code unchanged on submission.

## Candidate privacy

All candidate reads, including binary resume retrieval, share `application_scope` in
`queries/applications.py`. `jobs.manage`, `reviews.assign` and `pay.view` alone do not grant
candidate access. `candidates.manage` reads all applications. Otherwise a user needs
`reviews.do` plus their own non-withdrawn review assignment, or `interviews.take` plus a
panel seat on a non-cancelled interview. Revoking a participation power removes access
on the next request. Unassigned record IDs return 404. No pay, screening calls or feedback
are included in this phase's responses. Review assignment and interview creation arrive
in later phases; access tests seed those existing tables directly.

Resume storage keys and public file URLs are never returned. PDFs can be embedded only
from the same origin using the existing frontend proxy; Word files always download.
Responses have `private, no-store`, `nosniff`, a restrictive CSP and a no-referrer policy.

## Anonymous career API

These paths start with `/api/v1/careers` and need no login or CSRF token. Public endpoints
never return candidate identifiers, candidate lookup results, resumes, internal job IDs,
counts, posting actor details or hiring-manager identities.

| Method and path | Contract |
|---|---|
| `GET /jobs/` | Open jobs in active departments with a live career-page channel |
| `GET /jobs/{slug}/` | Same publication rule; optional valid live `tracking_code` also enables direct LinkedIn/Indeed links |
| `GET /consent/` | Current approved notice `version` and `text`; 503 until intake is configured |
| `POST /jobs/{slug}/apply/` | Multipart form fields below plus one `resume` file; synchronous transactional storage; generic 202 receipt |

Multipart fields (individual named fields, not a JSON blob):

| Field | Required / validation |
|---|---|
| `full_name`, `email`, `phone`, `city` | Required; bounded lengths and valid email |
| `experience_years` | Decimal, 0 through 100, at most two fractional digits |
| `notice_period_days` | Integer, 0 through 1095 |
| `class_10`, `class_12`, `degree` | Required qualification text |
| `masters` | Optional qualification text |
| `consent` | Required true; form value `true` |
| `consent_version` | Must equal the version just shown by the career form |
| `bot_token` | Fresh server-verified Turnstile token; widget action `recruitment_apply` |
| `tracking_code` | Optional; if absent requires live career-page channel; if supplied must belong to this job and be live |
| `resume` | Exactly one file, 1 byte through 5 MiB, PDF/DOC/DOCX |

Unexpected and repeated fields are rejected. Source is resolved from the channel row;
clients cannot choose an actor, stage, arbitrary source or referred employee.
The server timestamps consent and archives the notice text under its version. Changing
the notice text requires a new version. Each new application has its own consent receipt,
including when the same candidate later applies for another job. Candidate `delete_after`
is the date three calendar years after initial intake (Feb 29 maps to Feb 28). This is a
review date, not automatic deletion; the retention/deletion policy is still awaiting approval.
`anonymize_candidates` only lists eligible candidates until then. Once a candidate is anonymized,
`full_name` is `Removed candidate` and `email` is null. See `DATA_PROTECTION.md`.

`GET /api/v1/recruitment/retention/` lists candidates past their review date, for people with
`candidates.manage`. Each item has `candidate_id`, `full_name`, `delete_after`, `applications` and
`last_applied_at`. It is read only. HR gets a portal alert and an email on the first of each month if the list is
not empty; both link to `/recruitment/retention`, a page the frontend still needs.

Emails are normalized and unique ignoring case. Same email and same job yields the same
generic 202 receipt without creating another resume, application, consent or audit event.
Same email on a different job creates another application, resume and consent receipt.
Public submissions never modify an existing candidate's contact/qualification fields or
old consent: knowing an email address is not proof of ownership. HR can inspect the new
resume and resolve profile corrections through an authenticated workflow in a later phase.
No candidate email existence lookup is exposed. Public email ownership verification is
outside this phase; Turnstile reduces bots but does not establish an applicant's identity.

New records start at `applied`, with an initial stage event and privacy-filtered audit
event. Their actor is null, explicitly identified as public intake; no staff account is
impersonated. Phase 4 adds reviewer assignment, reminders, screening calls,
imports, job moves and manually queued rejection emails. See `REVIEW_AND_SCREENING_API.md`.
HR sends them to the manager. No application is assigned by itself.

## Configuration and abuse protection

Install dependencies and apply migration 0004:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe manage.py migrate
```

Configure the ignored backend `.env`:

```dotenv
TURNSTILE_SECRET_KEY=SET_LOCALLY
TURNSTILE_ALLOWED_HOSTNAMES=localhost
RECRUITMENT_INTAKE_PER_MINUTE=10
RECRUITMENT_CONSENT_VERSION=SET_APPROVED_VERSION
RECRUITMENT_CONSENT_TEXT=SET_HR_LEGAL_APPROVED_NOTICE
```

The frontend developer obtains/configures the Turnstile public site key and action.
Tokens are validated at Cloudflare's fixed HTTPS Siteverify endpoint with a timeout,
success/hostname/action checks, and local hashed-token uniqueness against replay.
Provider outages return 503; there is no environment switch to bypass bot checks.
See [Cloudflare's server verification contract](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/).

The database rate limit is shared across workers and counts submissions before form
validation, including invalid and oversized attempts. The fixed minute bucket defaults
to 10 attempts per connecting IP; a boundary can allow two buckets close together.
Peer IPs are HMAC-hashed with Django's secret. Arbitrary forwarding headers are ignored.
Deploy behind a proxy that normalizes the actual client into `REMOTE_ADDR`, restricts direct
backend access, caps the full request at 6 MiB and applies connection/global traffic limits.
Without proxy normalization, clients sharing the proxy IP share a rate bucket.
An upload handler also stops streams beyond 5 MiB. Uploaded files are not executed,
rendered or extracted. Content is inspected as a PDF, OLE Word document or bounded DOCX
package, independently of browser-provided MIME. Encrypted documents, invalid packages,
DOCX macros and excessive ZIP expansion are refused. Type inspection is not a malware
scanner; deployment should add file scanning before production acceptance, particularly
for legacy DOC documents. This phase does not promise malicious-content removal.

Schedule hourly:

```powershell
.\.venv\Scripts\python.exe manage.py prune_recruitment_intake
```

This removes expired token hashes and old rate buckets only. It never deletes candidates,
resumes, consent receipts, or audit history.

## Database and operational notes

Local verification: 211 backend tests passed (81 recruitment tests); selected full-backend
coverage is 99.05% and recruitment-only coverage is 99.81%. Checks include authorization,
CSRF, filtering, real PDF/DOCX inspection, mocked provider/DOC inspection, rate limits,
token replay, rollback, consent versioning, schema reversal and concurrent PostgreSQL
duplicate submissions. OpenAPI's multipart contract and Django system checks also passed.

Migration `0004_recruitment_intake` adds private `resume_contents` bytes, per-application
consent receipts, archived consent notices, rate buckets and used-token hashes. It also
allows null actors in stage/audit history for anonymous events. Existing staff behavior
continues to supply the authenticated actor; audit immutability remains enforced.
Do not edit applied migrations. Phase 4 uses 0005 and Phase 5 uses 0006; coordinate
0007 onward with the leave developer. Interview contracts are in INTERVIEWS_AND_FEEDBACK_API.md.

Private binaries are stored in PostgreSQL in this phase. Metadata, bytes, consent, stage
history and audit commit or roll back together, avoiding orphan files. This increases DB
and backup size; monitor capacity and define a private object-storage migration if resume
volume warrants it. No `MEDIA_URL` route serves them. Include bytes and consent archives
in backup/restore exercises. Candidate deletion, once approved and implemented, must
cascade through this data while retaining only non-personal permanent audit metadata.

Writes take the shared people graph advisory lock before job/employee row locks, serializing
department retirement, publication and intake checks. This favors correctness for the
initial deployment; monitor write throughput before scaling. Bot network calls and file
inspection happen before the business transaction. Do not wrap the entire request in an
outer transaction: protection counters and token consumption must survive a failed intake.

Rollback without anonymous history is supported. Once anonymous audit/stage events exist,
the reverse migration deliberately refuses to invent actors or destroy history; use a
reviewed forward data migration. Never reset a populated production schema.

Local automated verification is not staging acceptance. Before pilot use: configure an
approved notice, real bot widget, initial company user and real browser sign-in; integrate
the frontend form/preview; validate proxy limits, scanning, backups and permissions on staging.
