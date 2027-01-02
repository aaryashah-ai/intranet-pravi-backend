# Data protection: setup and operations

What the backend protects, how to deploy it, and which jobs to run.

## What is protected

| Data | Protection |
| --- | --- |
| Employee phone, personal email, birth date, wedding date, address, emergency contact | AES-256-GCM |
| Candidate email and phone; call pay, notes, other offers and reason for moving; résumé files | AES-256-GCM |
| Candidate email lookup | HMAC-SHA256, exact match only |
| Résumé files | SHA-256 checked on every download |
| Audit events | HMAC-SHA256 chain; edits and deletions are detectable |
| Answers, documents and contact details of new joiners | AES-256-GCM before they reach the database or S3, with row-level security. Opening a document is recorded in the audit trail |
| Login of a new joiner | Opens only their own forms until HR has verified them. Every other path refuses it |
| Leave documents, such as medical certificates | Encrypted, with row-level security. Opening one is recorded in the audit trail |
| Conversations with the assistant and its unfinished tasks | AES-256-GCM and row-level security: only their owner, also not a super admin. One per person: a new one deletes the last. Deleted after 30 days |
| Saved summaries of resumes and interview feedback | AES-256-GCM. Shown only to somebody who may read everything they were written from. Deleted after 90 days, and when the candidate is anonymised |
| Leave requests, leave ledger, notifications | PostgreSQL row-level security |

**Still readable in the database:** work emails, names, city, qualifications, leave reasons, interview feedback,
résumé file names, and queued messages, which include the candidate's email address until they are redacted.

## Keys

Generate each key separately:

```
python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
```

| Variable | Format | Protects |
| --- | --- | --- |
| `PII_ENCRYPTION_KEYS` | `v1:<key>` | Encrypted values |
| `PII_BLIND_INDEX_KEY` | `<key>` | Email lookup |
| `AUDIT_HMAC_KEYS` | `v1:<key>` | Audit chain |

- Keep them in the host's secret manager, never on the database server or in Git.
- **Back them up separately from the database. If `PII_ENCRYPTION_KEYS` is lost, the data cannot be recovered.**
- Development uses published keys when these are blank. Production refuses published, missing or repeated keys.

## First production deployment

Production also needs `DB_SSL_ROOT_CERT`, the path to the CA certificate that signed the database's certificate.
`DB_HOST` must match the name in that certificate.

1. Back up the database, if it already holds data, and stop the old web process and jobs. The old code cannot use
   the new schema.
2. As a PostgreSQL administrator, create the roles. Then set their passwords from the secret manager.
   ```
   psql -v ON_ERROR_STOP=1 -1 -f deployment/sql/roles.sql
   ```
3. Migrate with `DB_USER=pravi_migrator`: `python manage.py migrate`
4. As `pravi_migrator`, set the permissions:
   ```
   psql -v ON_ERROR_STOP=1 -1 -f deployment/sql/grants.sql
   ```
5. With `DB_USER=pravi_jobs`, encrypt existing rows: `python manage.py encrypt_existing_pii`. It is safe to stop and run again.
   `--dry-run` counts the rows first; `--verify` only checks.
6. Start the web process with `DB_USER=pravi_app` and the jobs with `DB_USER=pravi_jobs`.
7. If the database held real data, run `VACUUM FULL` on `employees`, `candidates`, `screening_calls` and
   `resume_contents` in a maintenance window. Old plaintext stays in the data files until then, and in older backups until they expire.

**On every later release, repeat steps 3 and 4.** A new table is unavailable to the app until `grants.sql` runs.

## Scheduled jobs

Run these with `DB_USER=pravi_jobs`, alongside the existing jobs.

| Command | When | Purpose |
| --- | --- | --- |
| `verify_audit_chain --expect <saved head>` | Daily | Fails if an audit event was changed or removed |
| `redact_outbox` | Daily | Clears messages 30 days after sending, or 90 days after creation if they failed |
| `prune_assistant` | Daily | Deletes conversations with the assistant after 30 days, or when their owner lost a permission they had then. Deletes saved summaries after 90 days |
| `remind_retention_review` | Monthly | Tells HR that candidates are past their review date, if there are any |
| `anonymize_candidates` | Daily | Lists eligible candidates. Changes nothing without `--apply` |
| `clean_onboarding` | Daily | Deletes answers and documents of people who did not join after 30 days, and replaced files |

`verify_audit_chain` prints the newest `sequence:hash`. **Save it outside the database** and pass it to the next run;
otherwise deletion of the newest events cannot be detected.

Message periods are set by `OUTBOX_SENT_RETENTION_DAYS` and `OUTBOX_FAILED_RETENTION_DAYS`. Queued messages are never redacted.

`anonymize_candidates --apply` is permanent and refuses to run until `CANDIDATE_ANONYMIZATION_APPROVED=true`. Set that only
after HR and legal approve the policy. It skips hired candidates, open applications and upcoming interviews. It does not remove past Google
Calendar events or Zoom meetings. After restoring a backup, run both cleanup jobs before reopening access.

## Changing a key

- **Encryption key:** put the new key first and keep the old one, for example `v2:<new>,v1:<old>`. Restart the web app and jobs, run
  `encrypt_existing_pii`, then remove `v1` after it succeeds. Keep the old key for as long as you keep backups that need it.
- **Audit key:** put the new key first. Never remove an old one; older events need it.
- **Email lookup key:** stop the web app, change the key, run `encrypt_existing_pii --rebuild-blind-index`, then start again.

## Rules for new code

- Use `@audited_transaction`, or `@write_transaction` for people and recruitment, on any service that records an audit event.
  Locks are always taken in the order audit chain, people graph, rows; another order can deadlock.
- Read and write encrypted columns only through `apps/common/security/fields.py`.
- Never put a birth or wedding date, or a reason for leave, in a message or an audit event. The dashboard shows colleagues the day of a birthday or
  anniversary, never the year.
- Wrap any endpoint that reads leave or notification tables with `with_rls`. Without it the query returns no rows in production.
- When a migration adds an append-only table, or one whose rows are deleted, update `deployment/sql/grants.sql`.
- Verify incoming webhooks with `apps/common/security/signatures.py` before parsing the body.
- Store `content_sha256` when employee document upload is built.

## Limits

- Row-level security catches a forgotten filter. It does not stop someone who can run their own SQL as `pravi_app`.
- Encryption protects database copies and backups, not data the API returns to a signed-in user.
- Audited writes run one at a time.
