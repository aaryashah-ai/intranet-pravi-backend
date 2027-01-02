# Run the backend with Docker

This starts PostgreSQL and the backend on your computer so the frontend can connect to it.
You need Docker Desktop. Python is not required.

This setup is for local development only. Do not use this compose file on a server.

## 1. Start the backend

Run these from the `deployment` folder.

PowerShell:

```powershell
Copy-Item .env.example .env
docker compose up -d --build
```

macOS or Linux:

```bash
cp .env.example .env
docker compose up -d --build
```

Database migrations run automatically. Check that it works:

- <http://127.0.0.1:8000/api/v1/health/> returns `"status": "ok"`
- <http://127.0.0.1:8000/api/v1/docs> lists every endpoint

## 2. Set up sign-in

1. Ask the backend owner for `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, and put them in
   `deployment/.env`.
2. Apply the new values:

   ```
   docker compose up -d
   ```

3. Create your own account in your local database, using your company Google email:

   ```
   docker compose run --rm backend python manage.py bootstrap_super_admin --email you@praviresearch.com --name "Your Name"
   ```

This works once, for the first super admin. Add other users through the API.

## 3. Connect the frontend

In the frontend repository, `.env.local` needs:

```
BACKEND_URL=http://127.0.0.1:8000
```

`next.config.ts` must also keep the final `/` of each path. Without this, every request redirects
in a loop. Put these two lines **first** in the list returned by `rewrites()`:

```ts
{ source: "/api/:path*/", destination: `${backendUrl}/api/:path*/` },
{ source: "/accounts/:path*/", destination: `${backendUrl}/accounts/:path*/` },
```

Start it with `npm run dev`, then open <http://localhost:3000/accounts/google/login/>. After
signing in you return to `/`, and <http://localhost:3000/api/v1/me/> shows your account.

Rules for frontend code:

- **Always open `http://localhost:3000`**, not `127.0.0.1:3000`. Google sign-in and cookies
  depend on the exact address.
- **Call relative paths** such as `/api/v1/me/`. Next.js forwards them to the backend. Calling
  port 8000 from the browser fails, because the session cookie belongs to port 3000's origin.
- **Sign in with a normal link** to `/accounts/google/login/`, not with `fetch`.
- **Send the CSRF token on every write.** Call `GET /accounts/csrf/` once after sign-in. It sets
  the `csrftoken` cookie; send that value as the `X-CSRFToken` header. `apiRequest` in
  `src/shared/api/client.ts` already adds the header.
- **Keep the exact path.** Most paths end with `/`. Paths under `/api/v1/hrms/` do not.
- **Handle errors by status:** 401 means sign in again, 403 no permission or missing CSRF
  token, 409 the data changed or conflicts, 422 invalid input.
- **Use a new UUID as `request_id`** for each new action on endpoints that ask for it. Reuse it
  only to retry the same action.

Sign out with `POST /accounts/logout/` and the CSRF header.

## Everyday commands

| Task | Command |
|---|---|
| See backend logs | `docker compose logs -f backend` |
| Update after `git pull` | `docker compose up -d --build` |
| Stop, keep data | `docker compose down` |
| Stop and **delete all local data** | `docker compose down -v` |

## If something fails

| Problem | Fix |
|---|---|
| Port 8000 is in use | Set `BACKEND_PORT=8010` in `.env`, run `docker compose up -d`, and use the same port in `BACKEND_URL` |
| `google_login_not_configured` | Fill in the Google values, then run `docker compose up -d` |
| `account_not_authorized` | Your email has no account yet. Do step 2.3 |
| `redirect_uri_mismatch` from Google | The Google client must allow `http://localhost:3000/accounts/google/callback/` |
| `ERR_TOO_MANY_REDIRECTS` | Add the two `next.config.ts` lines from step 3 and restart `npm run dev` |
| Every write returns 403 | Open the site on `localhost:3000` and check that `X-CSRFToken` is sent |
| The backend does not start | Run `docker compose logs migrate` |

Emails, Slack messages and calendar bookings are not sent from this local setup.

## Staging server

One AWS server in Mumbai runs the frontend, the backend, PostgreSQL, the scheduled jobs and an HTTPS proxy.
The proxy sends `/api` and `/accounts` to the backend and every other address to the frontend.

| | |
|---|---|
| Address | <https://3-6-179-178.sslip.io> (temporary, until a company address is chosen) |
| AWS account and region | `153329477399`, `ap-south-1` |
| CloudFormation stack | `pravi-staging`, from [aws/staging.yaml](aws/staging.yaml) |
| Server | `i-02804436b6ccd99b3`, name `pravi-staging` |

### How a change reaches the server

Every push to `main` runs [the checks](../.github/workflows/backend-tests.yml). If all of them pass, GitHub:

1. builds the backend image and stores it in AWS, named after the commit;
2. builds the frontend image the same way, unless AWS already has that frontend version;
3. asks the server to run [server/deploy.sh](server/deploy.sh), which backs up the database, runs migrations, sets the
   database permissions, and starts the new version beside the old one. When the new one answers, the proxy sends everybody
   there, and the old one finishes its last requests and stops. **The site stays online.**

If the new backend or frontend does not start, the old one simply stays and the GitHub run fails. **Database changes are not
undone.** If the old version cannot use the changed database, restore the backup.

The checks include [tests/release.sh](tests/release.sh): real releases, also one that does not start, while visitors use the
site. It fails when one of their requests fails.

### Database changes without a pause

For a moment the old version works with the changed database. [release.py](../apps/common/db/release.py) reads the waiting
migrations. If they only add something (tables, columns that may be empty or have a default, indexes, rows), the site stays
online. **With any other change the site pauses for about half a minute**, as every release did before, and the log says why.

To avoid the pause:

- **Remove or rename in two releases.** First add the new column and use it. Remove the old one in a later release, when no
  running version reads it any more.
- **Say that you checked it.** If the old version also works with the change, for example an `UPDATE` of a few settings, add
  `keeps_old_version_working = True` to the migration class. With `False` the site always pauses.

GitHub holds no AWS keys. It gets temporary access that can only store images and run that one deploy command.

### Update the frontend

The frontend is in its own repository, [intranet-pravi](https://github.com/aaryashah-ai/intranet-pravi). **Merging there does
not change the server.** [server/frontend-version](server/frontend-version) holds the frontend commit that the server runs.
To put a newer one online:

1. Copy the full commit ID (40 characters) of the merged frontend change.
2. Replace the ID in `deployment/server/frontend-version`, and open a pull request in this repository.
3. Merge it when the checks pass. They also build that frontend version.

To go back, put the older ID in the file the same way.

The frontend repository is public, so GitHub can read it here. If it becomes private, the two checkout steps for it in
[the workflow](../.github/workflows/backend-tests.yml) need a token.

For public job applications, set the GitHub variable `TURNSTILE_SITE_KEY` in this repository. It is built into the pages, so
it takes effect with the next new frontend version.

### Commands on the server

There is no SSH. Connect with the AWS CLI and its
[Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html):

```bash
aws ssm start-session --target i-02804436b6ccd99b3 --region ap-south-1
sudo -i
```

| Task | Command |
|---|---|
| See what is running | `docker ps` |
| Backend logs | `docker logs --tail 100 -f $(docker ps -qf name=pravi-backend)` |
| Frontend logs | `docker logs --tail 100 -f $(docker ps -qf name=pravi-frontend)` |
| Scheduled job logs | `docker logs --tail 100 -f pravi-jobs-1` |
| Create the first administrator | `docker exec $(docker ps -qf name=pravi-backend) python manage.py bootstrap_super_admin --email you@praviresearch.com --name "Your Name"` |
| Go back to an older version | `bash /opt/pravi/current/deployment/server/deploy.sh <image>:<commit>`, for the previous version only |
| Back up now | `bash /opt/pravi/current/deployment/server/backup.sh manual` |

### Settings and secrets

They are encrypted in AWS Systems Manager > Parameter Store, never in Git:

| Parameter | Holds |
|---|---|
| `/pravi/staging/app-env` | Secret key, Google values, encryption keys, and any other value from [.env.example](../.env.example) |
| `/pravi/staging/db-env` | `DOMAIN` and the database passwords |

To send email from staging, follow [the messages guide](../docs/MESSAGES.md#email-on-staging).

After editing one, re-run the last deploy from the GitHub Actions page. **Keep a separate copy of the encryption keys.**
Encrypted data and its backups cannot be read without them. See [the data protection guide](../docs/DATA_PROTECTION.md). Do not change `DB_ADMIN_PASSWORD`; it is only used once.

**To change the web address:** add a DNS `A` record pointing to `3.6.179.178`, set `DOMAIN` in `db-env`, and re-run the
deploy. The certificate is created automatically. Google sign-in also needs
`https://<address>/accounts/google/callback/` in the Google client, and the real `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` in `app-env`.

### Sign in without Google

The page <https://3-6-179-178.sslip.io/accounts/staging/login/> lists invented people to open the intranet as: 2 admins, 1 HR,
2 managers and 5 employees. The current server was filled earlier and still has the previous 13 people. Enter the shared `STAGING_LOGIN_CODE` from `app-env` once, then click a person. You can switch to another person
without typing it again. Real accounts are not listed, but their email works under "Use another added account".

**Whoever has the code can sign in as any user, including the super admin.** Share it with testers only, and do not store real
company data while it is set.

The invented data was added once with `docker exec pravi-jobs-1 python manage.py seed_demo`. It cannot be removed piece by piece,
because the audit history is permanent: start with an empty database before using this server for real data.
To add this year's earlier leave to the same people, run it again with `--history`.

Changing the code signs out everyone who used it. Removing it turns the page off. Production cannot turn it on: only
`config/settings/staging.py` reads it. Google sign-in works alongside it.

### Backups

The database is copied to S3 every night at 01:30 India time and before each deploy, and kept for 30 days. To restore one,
which **replaces all current data**:

```bash
source /opt/pravi/server.env
aws s3 ls s3://$BUCKET/backups/
aws s3 cp s3://$BUCKET/backups/<file> /root/restore.dump
docker stop $(docker ps -qf name=pravi-backend) pravi-jobs-1
docker exec -i pravi-db-1 pg_restore -U postgres -d pravi_intranet --clean --if-exists --single-transaction < /root/restore.dump
# The audit check remembers the newest event, which a restore moves back.
rm -f /opt/pravi/state/audit-head
docker start $(docker ps -aqf name=pravi-backend) pravi-jobs-1
rm /root/restore.dump
```

### Not set up yet

- Google and [Microsoft](../docs/MICROSOFT_AUTH.md) sign-in, interview calendar bookings, public job applications, email and Slack need their values in `app-env`.
  See [MESSAGES.md](../docs/MESSAGES.md) for email and Slack.
- Nobody is alerted if the server, a scheduled job or a nightly backup fails.
- The server does not install system updates by itself.
- Behind the proxy, all public job applicants share one rate limit. Fix this before opening applications.
