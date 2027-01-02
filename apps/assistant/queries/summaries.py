"""Saved summaries. The caller has already read the sources with the person's own access."""
import json
from uuid import uuid4

from apps.common.db.queries import execute, fetch_one
from apps.common.security.fields import AI_SUMMARIES


def saved(application_id, kind, source_hmac):
    row = AI_SUMMARIES.open(fetch_one('SELECT id,body_enc FROM ai_summaries WHERE application_id=%s AND kind=%s AND source_hmac=%s',
                                      (application_id, kind, source_hmac)))
    return row and json.loads(row['body'])


def save(application_id, kind, source_hmac, body):
    row_id = uuid4()
    # Nothing is kept for somebody whose details were removed while the AI was writing.
    execute("""INSERT INTO ai_summaries (id,application_id,kind,source_hmac,body_enc)
        SELECT %s,a.id,%s,%s,%s FROM applications a JOIN candidates c ON c.id=a.candidate_id WHERE a.id=%s AND c.anonymized_at IS NULL
        ON CONFLICT (application_id,kind,source_hmac) DO NOTHING""",
            (row_id, kind, source_hmac, AI_SUMMARIES.seal(row_id, {'body': json.dumps(body)})['body_enc'], application_id))
