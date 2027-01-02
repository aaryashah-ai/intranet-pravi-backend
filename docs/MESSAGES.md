# Email and Slack messages

The API never sends messages itself. It stores them in `email_outbox`, and `send_messages` delivers them every
minute from the jobs container. Without the settings below, messages wait and nothing is sent.

## Settings

| Name | Value |
|---|---|
| `SITE_URL` | Address of the intranet, such as `https://intranet.example.com`. Added in front of links |
| `SMTP_HOST` | Mail server name. Blank keeps email off |
| `SMTP_SECURITY` | `starttls` (default, port 587) or `ssl` (port 465). Unencrypted sending is not offered |
| `SMTP_PORT` | Only if the provider uses another port |
| `SMTP_USER`, `SMTP_PASSWORD` | From the email provider |
| `EMAIL_FROM` | For example `Pravi Intranet <intranet@example.com>` |
| `EMAIL_REDIRECT_TO` | Staging only. Testers who receive every email, separated by commas |
| `SLACK_BOT_TOKEN` | Bot token (`xoxb-`). Blank keeps Slack off |

Any email provider that offers SMTP works, including Google Workspace and Amazon SES. The Slack app needs the bot
scopes `users:read.email`, `users:read` and `chat:write`. People are found by their company email.

On the staging server, `SITE_URL` is already set. Put the other values in `app-env`. Production settings refuse to
start with email or Slack on but no `https` `SITE_URL`, or with email on but no `EMAIL_FROM`.

## Email on staging

Demo people have addresses that do not exist, so staging sends every email, including recruitment email, to
`EMAIL_REDIRECT_TO` instead. The subject starts with `[For approver@…]` and copied people are listed in the text.
Staging refuses to start with `SMTP_HOST` but no `EMAIL_REDIRECT_TO`, and production refuses to start if it is set.
Slack is not redirected.

1. Create a free [Brevo](https://www.brevo.com) account, verify a sender address and create an SMTP key.
2. Add these to `/pravi/staging/app-env` and re-run the last deploy:

   ```
   SMTP_HOST=smtp-relay.brevo.com
   SMTP_PORT=587
   SMTP_USER=<login shown by Brevo>
   SMTP_PASSWORD=<SMTP key>
   EMAIL_FROM=Pravi Intranet <verified sender>
   EMAIL_REDIRECT_TO=<tester addresses>
   ```

3. Run `docker exec pravi-jobs-1 python manage.py send_test_email`.

Emails waiting from the last 7 days are sent to the testers when this is first turned on. Brevo's free plan has a
daily limit, so check it on their pricing page. Links open only where the frontend is served at `SITE_URL`.

## How emails look

Every email has the Pravi logo and the colours and fonts of the intranet, and a plain text version. The layout is
[email_html.py](../apps/common/services/email_html.py). The logo is part of the email, so it shows without loading anything. Gmail and Outlook
do not load fonts, so they show Georgia for headings and Segoe UI or Arial for text; Apple Mail loads the real ones from Google Fonts.
Emails to staff have a button to the intranet. Letters to candidates do not mention it.

## Leave emails

Leave of a super admin needs no approval, so it sends nothing.

Leave emails have an HTML version with the name, dates and number of days, and a plain text version. They never contain the
reason for the leave, the type of leave or the reason for a decision. If days are unpaid or only part was approved, the applicant and whoever
decides read it there. Copied people get their own email without unpaid days and without buttons. Emails to whoever has to decide have two buttons:

| Button | What it does |
|---|---|
| Approve | Opens the intranet and approves everything at once. To approve a part, open the request in the intranet. The employee gets the email that it was approved |
| Reject | Opens the intranet, which asks for the reason. The employee gets the email that it was rejected |

The approver has to be signed in, and Approve works for 30 days and only for them. How it is protected:
[LEAVE_API.md](LEAVE_API.md#approve-and-reject-in-emails). Without `SITE_URL` there are no buttons. On staging the buttons work for a
tester who is signed in as the person in `[For …]`.

## Automatic interview and feedback emails

| Email | Goes to | When |
|---|---|---|
| Interview scheduled, moved, cancelled | Candidate, interviewers, HR | After `sync_interviews` has booked the change in Google Calendar, so the link is always there |
| Feedback pending | Interviewer | Each working day after the reminder time (10:00), for interviews that ended before it |
| Feedback overdue | The job's hiring manager; its HR owner; the super admin with other admins in copy | Once each for each interview, the set hours after it ended without feedback (12, off and 24 at first). Only on working days after the reminder time |

HR is whoever scheduled the interview and the HR owner of the job. Somebody who has two parts gets one email. The rules:

- `interviews.told` remembers who knows about the booking and which time. Somebody new reads "scheduled", a new time reads "moved", and
  an interviewer who was replaced reads that they are no longer needed. Nobody hears twice about the same change.
- A newer change replaces emails that have not left yet (`last_error` is `superseded`).
- Invitations expire when the interview starts. If an address is refused, HR gets a notification and can send it again from the interview.
- Candidates' replies go to HR. Candidate emails can never contain the reason for a change or a link to the intranet.

People with `templates.edit` (HR, admins and super admins by default) can replace the subject and HTML of each email under Email templates, or switch it off. The emails, eleven for interviews and four for
onboarding, their
placeholders and built-in designs are in [automatic_emails.py](../apps/recruitment/services/automatic_emails.py).

| Endpoint under `/api/v1/recruitment/` | What it does |
|---|---|
| `GET automatic-emails/` | All of them, with placeholders and built-in design |
| `PUT automatic-emails/{key}/` | Save `subject`, `html` and `is_active`. Saving the built-in design goes back to it |
| `POST automatic-emails/{key}/preview/` | The email filled in with invented details |
| `POST automatic-emails/{key}/test/` | Sends that to the person asking, and nobody else |
| `POST interviews/{id}/emails/{message_id}/send-again/` | Repeats a failed email (`interviews.schedule`) |

The HTML may contain styles, but no scripts, forms or frames. Pictures need a public `https` address, or `cid:logo@pravi` for our logo.
Values are escaped, because candidates type their own name.

## Hiring messages to staff

The subject names the candidate, the job and, with an interview, the round and the time, for example
"Interview scheduled: Asha Rao, Research Analyst, round 1, 5 Jan at 11:00". The notification in the portal leaves the
name out of the stored text, and the screen adds it for people who may see the candidate. Messages never contain pay,
call notes, feedback or resume text. An email is cleared together with the candidate's details.

Interview changes reach staff this way only in the portal. Their emails are the automatic ones above.

## What happens to a message

| `status` | `last_error` | Meaning |
|---|---|---|
| `queued` | empty | Waiting for its first attempt |
| `queued` | set | The mail server or Slack was unavailable. Tried again after 1, 2, 4 minutes, up to every hour |
| `sent` | empty | Accepted by the mail server or Slack |
| `failed` | `email_address_refused`, `slack_users_not_found` | The person cannot be reached. Not tried again |
| `failed` | `expired` | Not delivered within 7 days, or before the interview started |
| `failed` | `superseded` | A newer change of the interview replaced it before it was sent |
| `failed` | `unexpected_error` | See the jobs log |

- Messages older than 7 days are never sent. This stops a flood of old alerts when sending is first turned on, but
  it includes rejection emails to candidates, so send those again by hand if needed.
- When a service is unavailable, the rest of its messages wait for the next run instead of failing.
- If the server stops during a delivery, the message is sent again after 5 minutes, so a rare duplicate is possible.
- Only fixed error codes are stored, because server answers can contain addresses.
