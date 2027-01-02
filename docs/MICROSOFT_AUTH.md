# Sign-in with Microsoft

Optional, beside [Google sign-in](GOOGLE_AUTH.md). Leave the values blank to keep it off. Google is always required.

The company needs its own Microsoft 365 or Entra ID organization ("tenant"). Personal Outlook accounts, guests and
people from other organizations cannot sign in.

## Set it up

1. In the [Microsoft Entra admin center](https://entra.microsoft.com), open **App registrations** and choose **New registration**.
   - Supported account types: **this organizational directory only** (single tenant)
   - Redirect URI: type **Web**, `https://<address>/accounts/microsoft/callback/`.
     For local work add `http://localhost:3000/accounts/microsoft/callback/`.
2. Copy the **Application (client) ID** and the **Directory (tenant) ID** from the overview page.
3. Under **Certificates & secrets**, create a client secret and copy its **Value**, not its ID. Note when it expires:
   sign-in with Microsoft stops on that day until there is a new one.
4. Under **API permissions**, the delegated Microsoft Graph permissions `openid` and `profile` are enough. If your
   organization does not let people accept apps themselves, choose **Grant admin consent**.
5. Fill in these values, in `.env` locally or in `/pravi/staging/app-env` for staging. Never commit them:

   ```dotenv
   MICROSOFT_TENANT_ID=<directory ID>
   MICROSOFT_CLIENT_ID=<application ID>
   MICROSOFT_CLIENT_SECRET=<secret value>
   MICROSOFT_REDIRECT_URI=http://localhost:3000/accounts/microsoft/callback/
   ```

   On staging, `MICROSOFT_REDIRECT_URI` follows from the web address, so leave it out there.

A server refuses to start when only some of the values are there.

## Who can sign in

- The Microsoft sign-in name must be the same as the person's email in the intranet, on a domain in
  `GOOGLE_ALLOWED_DOMAINS`. Nobody gets an account by signing in; HR adds people first.
- The first sign-in links the account to the person's permanent Microsoft ID (`oid`). Another Microsoft account is
  refused from then on, even with the same address. One person can use both Google and Microsoft.
- **Whoever manages the Microsoft tenant can give an account any address on the company's domain, and so open the
  intranet as that person** if they have not linked Microsoft yet. Google Workspace admins have the same power. Protect both.
- Someone who leaves must be deactivated in the intranet, as with Google. Blocking them at Microsoft stops new
  sign-ins, but an open session lasts up to eight hours.

## Endpoints

| Endpoint | Behavior |
|---|---|
| `GET /accounts/microsoft/login/` | Redirects to Microsoft. Use a normal link, never fetch |
| `GET /accounts/microsoft/callback/` | Starts the session and opens `/`, or returns to `/login?error=<code>` |

| Error code | Meaning |
|---|---|
| `microsoft_login_not_configured` | The values above are missing or wrong |
| `microsoft_login_cancelled` | The person stopped, or Microsoft refused |
| `microsoft_unavailable` | Microsoft did not answer, or refused the client secret, for example because it expired |
| `invalid_microsoft_response`, `invalid_microsoft_identity` | The token did not pass a check |
| `company_account_required` | A guest, or an address on another domain |
| `account_not_authorized` | Not added to the intranet, inactive, or linked to another Microsoft account |
| `invalid_login_state` | The attempt is older than 10 minutes, already used, or from another browser |

Sessions, state, nonce and PKCE work as described in [GOOGLE_AUTH.md](GOOGLE_AUTH.md#access-and-session-rules).
The token's signature, expiry, audience and issuer are checked with PyJWT against the tenant's published keys. The
`email` claim is ignored, because Microsoft does not verify it.
