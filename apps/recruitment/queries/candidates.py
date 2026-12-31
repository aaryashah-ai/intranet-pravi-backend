"""The only module that writes candidate contact details or looks candidates up by email."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from apps.common.db.queries import fetch_one
from apps.common.security.fields import CANDIDATES

PROFILE = ('full_name', 'city', 'experience_years', 'notice_period_days', 'class_10', 'class_12', 'degree', 'masters')


def find(email):
    # The second condition covers rows that encrypt_existing_pii has not converted yet.
    return fetch_one('SELECT id FROM candidates WHERE email_hmac=%s OR lower(email)=%s FOR UPDATE',
                     (CANDIDATES.lookup('email', email), email.strip().lower()))


def create(values, delete_after, *, consent_at=None, consent_version=None):
    """Return the new row, or None if the email is taken. Callers hold the shared write lock."""
    if find(values['email']):
        return None
    candidate_id = uuid4()
    row = {**{key: values.get(key) for key in PROFILE}, 'skills': Jsonb(values.get('skills') or []), **CANDIDATES.seal(candidate_id, values),
           'id': candidate_id, 'delete_after': delete_after, 'consent_at': consent_at, 'consent_version': consent_version}
    return fetch_one(f"""INSERT INTO candidates ({','.join(row)}) VALUES ({','.join(['%s'] * len(row))})
        ON CONFLICT (email_hmac) DO NOTHING RETURNING id""", tuple(row.values()))
