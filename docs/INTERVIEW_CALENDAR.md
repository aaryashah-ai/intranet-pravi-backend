# Interview calendar, Google Meet and Zoom

Each scheduled interview gets one Google Calendar event owned by a dedicated company
organizer account. The interviewers, the HR user who scheduled it, the job's HR owner and the candidate are
guests, so it appears in their calendars. Our own email tells them ([MESSAGES.md](MESSAGES.md)); Google writes only to
guests who do not use Google Calendar. On staging the only guests are the testers in `EMAIL_REDIRECT_TO`. The first panel
member's saved preference selects one link: Google Meet, Zoom, or none for in person.

## How it works

1. HR schedules, moves or cancels through the interview API. The change is saved at once
   with `integration_status=pending`; no provider is called during the request.
2. `python manage.py sync_interviews` applies the latest saved state. Run it every minute.
3. Success sets `synced` and `meeting_link`. Moving or cancelling updates the same event.

Temporary failures are retried after 1, 2, 4, 8 and 16 minutes. The sixth failure, or an error
that retrying cannot fix, sets `failed`, stores a fixed code in `sync_error` and queues an
alert to the HR user who scheduled the interview. After fixing the cause, call
`POST /api/v1/recruitment/interviews/{id}/retry-sync/` (`interviews.schedule`, no body). It
returns the interview, or 409 when its booking has not failed.

Rules to know:

- New invitations go out only while the application is Interviewing and the interview has not
  ended. Rejecting, holding or withdrawing a candidate does **not** cancel an existing event:
  HR cancels the interview, which is allowed at any stage.
- Guests cannot see each other's addresses. The event holds only the job title, round, time
  and link; never notes, pay, feedback or the reschedule reason.
- Changing an interviewer's preference affects later bookings only.
- When Zoom is configured, a Zoom booking that exceeds the host's simultaneous meetings
  returns 409.

## Google setup (Workspace administrator)

1. Create a dedicated Workspace user, for example `interviews@your-domain`. Its calendar owns
   every event, so do not use a personal account.
2. In the Google Cloud project, enable the Google Calendar API. Keep the OAuth consent screen
   **Internal**; refresh tokens of an External app in Testing expire after seven days.
3. Create an OAuth client of type **Desktop app**. It is separate from the sign-in web client.
4. Set `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET` and
   `GOOGLE_CALENDAR_ORGANIZER_EMAIL` in `.env`.
5. On a computer with a browser, run `python manage.py authorize_interview_calendar`, sign in
   as the organizer account and store the printed `GOOGLE_CALENDAR_REFRESH_TOKEN` as a secret.

## Zoom setup (only if interviewers use Zoom)

1. Create and activate a **Server-to-Server OAuth** app in the Zoom Marketplace.
2. Add the scopes `meeting:write:meeting:admin`, `meeting:update:meeting:admin`,
   `meeting:delete:meeting:admin` and `meeting:read:list_meetings:admin`.
3. Set `ZOOM_ACCOUNT_ID`, `ZOOM_CLIENT_ID`, `ZOOM_CLIENT_SECRET` and `ZOOM_HOST_EMAIL` (a
   licensed user in that account).
4. Set `ZOOM_MAX_CONCURRENT_MEETINGS` to what the host's plan allows; the default is 1.
5. Allow joining before the host in the Zoom account settings: nobody signs in as the host.

## Running it

Apply migration 0008, then schedule the command every minute (cron, Task Scheduler or the
hosting platform's scheduler). Overlapping runs are safe. Without Google settings the command
exits with an error and interviews stay pending.

## Acceptance test before real candidates

Automated tests use fake providers. With real credentials and test people, check that:

- a Meet and a Zoom interview reach all three calendars with one invitation each;
- moving and cancelling change the same event;
- a candidate with a non-company address can join both. In Meet an interviewer may need to
  admit them, depending on the Workspace settings.
