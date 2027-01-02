# Onboarding

From the accepted offer to an employee with access. Why it works like this: [HIRE_TO_EMPLOYEE_PLAN.md](HIRE_TO_EMPLOYEE_PLAN.md).
The code is in `apps/onboarding`.

## The switch

| `ONBOARDING_MODE` | Where | Effect |
|---|---|---|
| `practice` | Staging, local, tests | Every step works. The intranet login and employee record are really made, in the test database. Nothing happens at Google and no email is sent; answers say what production `would` do. Files stay in the database |
| `off` | Production, the default | Every path answers 404 and `/me/` leaves out `onboarding.manage` |
| `live` | Production with `ONBOARDING_LIVE=true` | Google accounts, S3 and emails are real. The server does not start when a setting is missing |

People who practised are marked `is_practice` and are ignored in live mode. The settings are listed in `.env.example`.

## Status

`creating` (→ `needs_help` → `creating`) → `sent` → `to_verify` → (`sent_back` → `to_verify`) → `done`. `stopped` when they do not join.

## The login of a new joiner

The login exists before the forms are verified. `users.is_joining` marks it and `users.onboarding_id` names the person.

- Until the verification every path of the intranet answers 403. Only `/me/` and `/my-onboarding/` work.
- `/me/` has `is_joining`, so the frontend shows the forms instead of the intranet.
- A new path is closed for them by default. Use `JoinerAuth` or `AnySessionAuth` only for paths they really need.

## Documents that are still missing

A new joiner can send the forms without a document, and HR can verify them: the intranet opens and the document stays
pending. Every file that is there still has to be checked. They get a notice in the portal at once, and in live mode an email at their company
address; the daily `remind_onboarding` job repeats both every day until every required or promised document is in. The notice
opens `/settings/documents`, where they upload.
A promised document counts from its day. A document HR asks for again is pending as well.

## For HR: `/api/v1/onboarding/`

All need `onboarding.manage`, which HR and super admins have and a super admin can give to others. Starting and verifying also need `people.manage`.
Paths that change something answer `{joiner, would}`; `would` is always empty in live mode.

| Path | What it does |
|---|---|
| `GET /` | Everybody, and `to_start`: people who accepted an offer and were not started yet |
| `POST /` | Start somebody, with `application_id` or with name, job title and private email. `create_google` is false when HR makes the Google account by hand. `forms` are the forms this person gets, in that order, at least one: `{id}` for a template as it is, or `{id, name, questions}` for this person only. The template stays as it is; `id` is null for a form that comes from no template |
| `GET /setup/?application_id=` | Teams, and what the pop-up fills in for this candidate |
| `GET /address/?name=` or `?full_name=` | Is this company address free, or a free one for this name |
| `GET`, `POST /forms/` | The form templates with their questions, or a new one: `name`, `is_default` (chosen already when HR starts somebody) and `questions`. A question of `kind` `file` asks for files, every other kind for text |
| `PUT`, `DELETE /forms/{id}/` | Change or delete a template. Forms that were already sent keep their questions. `fills` in the answer names the field of the employee record. The backend finds it by the name of the question (`RECORD` in `services/forms.py`), and a renamed question can lose it. When two chosen forms ask for the same field, the new joiner is asked once |
| `GET`, `PATCH /{id}/` | One person with answers. A new private email makes the old link useless |
| `POST /{id}/send/` | The first email again, with a new link. Also a new first password when the old one was seen and nobody has signed in yet |
| `POST /{id}/practice-link/` | The address of the sign-in page. Practice only |
| `POST /{id}/check/` | `answer_ids`, `state` (`ok`, `again`, `open`) and a `reason` for `again`. After `done` only for uploaded documents; `again` then tells the employee at once |
| `POST /{id}/send-back/` | Opens only the answers marked `again`. `would` is empty here: the page of the new joiner asks for them |
| `POST /{id}/verify/` | Everything is checked: make the employee record and open the intranet. `joining_on` when it is not known yet |
| `POST /{id}/try-again/` | After `needs_help`. `google_by_hand` when HR made the Google account, `company_name` for another address |
| `POST /{id}/stop/` | Does not join. For people from the ATS, use `did_not_join` there |
| `GET /employees/{employee_id}/` | Documents of somebody who works here, and `answers` that have no field in the employee record, for the person page |
| `GET /files/{id}/` | One decrypted document. Every opening is in the audit trail |

Applications carry `onboarding_id` and `onboarding_status`.

`GET /recruitment/todo/` has the lines `onboarding_start`, `onboarding_help`, `onboarding_verify`, `onboarding_late`, `onboarding_document` (uploaded after the start,
not checked) and `onboarding_missing` (promised day is over). They have `onboarding_id` and no `job_id`. They belong to the HR person in charge (`hr_id`). When that person
left or lost the access, they and the messages go to all of HR, or to the super admins when there is no HR. The next one who works on it is in charge.

## For the new joiner: `/api/v1/my-onboarding/`

With the normal company sign-in, and only while `is_joining` is true.

| Path | What it does |
|---|---|
| `GET /` | Status, and the answers while the forms are open. After sending it returns no answers any more |
| `PATCH /answers/{id}/` | `value`, or `later_on` for a document that may come later |
| `POST /answers/{id}/files/`, `DELETE /answers/{id}/files/{file}/` | PDF, JPG or PNG up to 5 MB. Files can be replaced, never downloaded |
| `POST /submit/` | Send all forms, with the version of the notice they agreed to |

## After the verification: `/api/v1/my-documents/`

For everybody who works here, about their own documents only.

| Path | What it does |
|---|---|
| `GET /` | Their documents. Empty for people who came without an onboarding |
| `POST /{id}/files/`, `DELETE /{id}/files/{file}/` | Only for a document that was promised for later, or that HR asked for again. `can_change` says which |
| `GET /files/{file}/` | One of their files. Recorded in the audit trail |

## The sign-in page: `/api/v1/welcome/`

Behind the first email, for somebody who cannot sign in yet. It shows the company address and the first password, never the forms.

Both take `{key}`, the part of the link after `#`. The link is enough by itself, so there is no session or cookie.

| Path | What it does |
|---|---|
| `POST /` | Name, company address and until when the forms are needed |
| `POST /password/` | The first Google password, once. `null` when it was already shown |

A link ends after 14 days, when the email is sent again, when the private address changes, or when they do not join.

## Emails

The wording is in `recruitment/services/automatic_emails.py` with the keys `onboarding_form`, `onboarding_again`, `onboarding_reminder` and `onboarding_ready`, and is edited like
the other automatic emails. `onboarding_form` must contain `{{sign_in_link}}` and cannot be switched off. Links are made while an email
is sent, so the queue never holds them.

## Jobs

`deployment/server/jobs.py` runs them. They do nothing in practice mode, except `clean_onboarding`.

| Command | When | Purpose |
|---|---|---|
| `create_accounts` | Every minute | Google account, then the login and the first email. Suspends the Google account of people who did not join. Safe to repeat |
| `remind_onboarding` | 09:30 | Three days before the due date, on the day, then every three days, five times at most. Tells people who work here about a promised document on its day |
| `clean_onboarding` | Daily | Deletes the answers and documents of people who did not join after 30 days, replaced files, and files without a record |
