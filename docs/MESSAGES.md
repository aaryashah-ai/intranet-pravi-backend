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
| `SLACK_BOT_TOKEN` | Bot token (`xoxb-`). Blank keeps Slack off |

Any email provider that offers SMTP works, including Google Workspace and Amazon SES. The Slack app needs the bot
scopes `users:read.email`, `users:read` and `chat:write`. People are found by their company email.

On the staging server, `SITE_URL` is already set. Put the other values in `app-env`. Production settings refuse to
start with email or Slack on but no `https` `SITE_URL`, or with email on but no `EMAIL_FROM`.

Staging has demo people whose addresses do not exist. Clear their waiting messages before turning email on there,
or the bounces can harm the company domain's reputation.

## What happens to a message

| `status` | `last_error` | Meaning |
|---|---|---|
| `queued` | empty | Waiting for its first attempt |
| `queued` | set | The mail server or Slack was unavailable. Tried again after 1, 2, 4 minutes, up to every hour |
| `sent` | empty | Accepted by the mail server or Slack |
| `failed` | `email_address_refused`, `slack_users_not_found` | The person cannot be reached. Not tried again |
| `failed` | `expired` | Not delivered within 7 days |
| `failed` | `unexpected_error` | See the jobs log |

- Messages older than 7 days are never sent. This stops a flood of old alerts when sending is first turned on, but
  it includes rejection emails to candidates, so send those again by hand if needed.
- When a service is unavailable, the rest of its messages wait for the next run instead of failing.
- If the server stops during a delivery, the message is sent again after 5 minutes, so a rare duplicate is possible.
- Only fixed error codes are stored, because server answers can contain addresses.
