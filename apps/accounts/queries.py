"""Google and Microsoft identities, and one-use login state. Business data uses raw SQL."""

from apps.common.db.queries import execute, fetch_all, fetch_one


def save_attempt(*, state_hash, binding_hash, nonce, verifier):
    execute("DELETE FROM google_login_attempts WHERE expires_at <= now()")
    execute(
        """INSERT INTO google_login_attempts (state_hash, binding_hash, nonce, code_verifier)
        VALUES (%s, %s, %s, %s)""", (state_hash, binding_hash, nonce, verifier),
    )


def consume_attempt(*, state_hash, binding_hash):
    # DELETE RETURNING consumes the attempt atomically, including across workers.
    return fetch_one(
        """DELETE FROM google_login_attempts
        WHERE state_hash = %s AND binding_hash = %s AND expires_at > now()
        RETURNING nonce, code_verifier""", (state_hash, binding_hash),
    )


def lock_active_account(email):
    return fetch_one(
        "SELECT id FROM users WHERE lower(email) = %s AND is_active = TRUE FOR UPDATE", (email,),
    )


def find_identity(*, user_id):
    return fetch_one("SELECT subject FROM google_identities WHERE user_id = %s", (user_id,))


def bind_identity(*, user_id, subject, hosted_domain):
    execute(
        """INSERT INTO google_identities (user_id, subject, hosted_domain)
        VALUES (%s, %s, %s)""", (user_id, subject, hosted_domain),
    )


def identity_matches(*, user_id, subject):
    return fetch_one(
        "SELECT hosted_domain FROM google_identities WHERE user_id = %s AND subject = %s",
        (user_id, subject),
    )


def find_microsoft_identity(*, user_id):
    return fetch_one("SELECT subject, tenant_id FROM microsoft_identities WHERE user_id = %s", (user_id,))


def bind_microsoft_identity(*, user_id, subject, tenant_id):
    execute(
        """INSERT INTO microsoft_identities (user_id, subject, tenant_id)
        VALUES (%s, %s, %s)""", (user_id, subject, tenant_id),
    )


def demo_accounts():
    """People added by seed_demo and new joiners of practice onboarding, for the staging sign-in page."""
    return fetch_all(
        """SELECT u.email, u.name, u.role, u.is_joining, e.job_title FROM users u LEFT JOIN employees e ON e.user_id = u.id
        WHERE u.is_active AND (lower(u.email) LIKE 'demo.%%' OR u.onboarding_id IS NOT NULL)
        ORDER BY u.is_joining DESC, array_position(ARRAY['super_admin', 'admin', 'hr', 'employee'], u.role), e.joined_on, u.name""", (),
    )
