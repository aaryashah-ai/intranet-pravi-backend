# Company Google sign-in

The backend supports Google Workspace login and, optionally, [Microsoft login](MICROSOFT_AUTH.md). There is no password login, public
registration, email/password reset, or development identity header. Existing accounts
must be provisioned before sign-in. A valid company Google account alone does not grant
access to the intranet or create a user automatically.

## Local configuration

1. Create a Google Cloud OAuth **Web application** client for the company. Configure the
   consent screen for internal use when the Workspace organization supports it.
2. Register this exact redirect URI for the existing Next.js development proxy:
   `http://localhost:3000/accounts/google/callback/`.
3. Add these values to backend `.env` locally, never to Git:

   ```dotenv
   GOOGLE_CLIENT_ID=your-web-client-id.apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=your-client-secret
   GOOGLE_REDIRECT_URI=http://localhost:3000/accounts/google/callback/
   GOOGLE_ALLOWED_DOMAINS=your-company-domain.com
   DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:3000
   ```

   Replace the domain with the actual Google Workspace domain. `gmail.com` and
   `googlemail.com` are refused because they do not identify a company. Comma-separated
   exact Workspace domains are supported. Subdomains are not implicitly allowed.
4. Install backend requirements and run `python manage.py migrate`. Migration 0003 adds
   permanent Google identity bindings and short-lived login attempts. It does not change
   existing user roles or powers.
5. Before the first login, provision the first account:

   ```powershell
   python manage.py bootstrap_super_admin --email your.name@your-company-domain.com --name "Your Name"
   ```

   This is an offline database-operator action, allowed only when no active super admin
   exists. It creates no password and does not link a Google identity before verification.
   It grants the super-admin starting powers except calls.log and records audit events.
   It refuses existing email addresses rather than elevating an existing account silently.
6. Run Django. The frontend developer should expose a Google sign-in link that navigates
   to `/accounts/google/login/` through the existing proxy. For integration testing with
   that proxy running, navigate to `http://localhost:3000/accounts/google/login/`.
   Use the same hostname throughout (do not switch between localhost and 127.0.0.1).

Google credentials and the real company domain have not been supplied in this workspace.
Login returns HTTP 503 until configured. Production settings also refuse startup without
valid Google configuration. Provider tests use generated test tokens and mocked network
responses; a real browser login with the company OAuth client is still required.

## Endpoints and frontend integration contract

We own backend authentication only. The frontend team owns login/logout controls,
loading and error states, and connecting screens to these endpoints.

| Endpoint | Behavior |
|---|---|
| `GET /accounts/google/login/` | Browser navigation redirects to Google; do not use fetch for navigation |
| `GET /accounts/google/callback/` | Validates the callback, creates a server session, then redirects to `/` |
| `GET /api/v1/me/` | Current account and current powers, or 401; response is not cacheable |
| `GET /accounts/csrf/` | Non-cacheable CSRF token response and cookie |
| `POST /accounts/logout/` | Requires CSRF; invalidates this browser's backend session |

The existing Next.js `/accounts` and `/api` rewrites keep requests on the same browser
origin. The frontend must send same-origin credentials. Unsafe API requests and logout must
include `X-CSRFToken`; fetch `/accounts/csrf/` first if needed. Do not introduce a separate
frontend token store or expose OAuth credentials through NEXT_PUBLIC environment values.

Failures return a short JSON error without provider token details. A failed/cancelled
login must be restarted from the sign-in link. Redirects always return to `/`; user-supplied
next URLs are ignored. No Google access/refresh token is retained, so Calendar or email
authorization must be implemented separately with its own scopes and consent.

## Access and session rules

- The authorization-code flow uses S256 PKCE, random state and nonce. State is bound to
  the initiating browser and atomically consumed from PostgreSQL once, expiring after
  10 minutes. Expired attempts are pruned on subsequent login starts.
- Google's official `google-auth` verifier checks signatures, expiry, issued-at, audience
  and issuer. The app also checks nonce, authorized party, verified email and hosted-domain
  claim (`hd`). Both the hosted domain and email domain must be in the exact configured list;
  Google's `hd` request hint alone is not authorization.
- The verified email must match an active pre-provisioned users row. First login binds
  its permanent Google subject; a changed subject is refused even if the email matches.
- Database sessions use HttpOnly, SameSite=Lax cookies, an eight-hour lifetime, session
  replacement at login and CSRF token rotation. Roles, active status and grants are read
  again on each request. Deactivation, domain removal, email changes and revoked powers
  take effect without waiting for the session to expire. Logout clears the current
  application session; it does not sign the user out of Google globally.
- `request.auth` remains `AuthenticatedUser(id, email, name, role, permissions)`. Modules
  keep using the shared helpers; the old X-Dev-User-ID header has no effect.

## Production operations

Use HTTPS on the shared frontend/proxy origin and register its exact callback URL in Google.
Set a strong Django secret, allowed hosts and trusted frontend origins; use production
settings for secure cookies and HTTPS enforcement. The proxy must overwrite forwarded
protocol headers. Avoid access-log query strings on the callback route because they carry
short-lived authorization codes. Google client secrets belong in deployment secret storage.

Run Django's `clearsessions` periodically. Expired login-attempt pruning occurs on login
starts. Add ingress rate limits for `/accounts/google/login/` and `/accounts/google/callback/`
before public deployment. Use a database runtime role that cannot alter schema or drop
audit protection. Do not expose staging to real users before the live sign-in check.

Local validation: 88 tests passed; coverage was 98.10% across the checked backend modules.
Migration 0003 is applied locally. The production-settings deployment check has no errors
and reports the existing HSTS-preload warning because preloading is intentionally disabled;
decide that deployment option after the final domain and HTTPS rollout are confirmed.

## References

- [Google OpenID Connect server flow](https://developers.google.com/identity/openid-connect/openid-connect)
- [Google ID-token verifier](https://google-auth.readthedocs.io/en/latest/reference/google.oauth2.id_token.html)
- [Django server-side sessions](https://docs.djangoproject.com/en/6.0/topics/http/sessions/)
