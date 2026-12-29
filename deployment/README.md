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

Emails, Slack messages and calendar bookings are not sent from this setup.

## For servers

The `Dockerfile` can also be used on a server. By default it uses the production settings, which
require HTTPS, a real secret key, host names and Google values. The server's compose file, HTTPS
proxy, scheduled jobs and backups are not set up yet.
