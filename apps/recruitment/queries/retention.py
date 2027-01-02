"""SQL that removes message text and candidate details once they are no longer needed."""
from apps.common.db.queries import execute, fetch_all, fetch_one

REDACTED = """subject='',body='',body_html=NULL,reply_to=NULL,data='{}',cc_emails='[]',to_email='redacted@invalid',redacted_at=now()"""
EXPIRED = """redacted_at IS NULL AND ((status='sent' AND sent_at < now()-make_interval(days=>%s))
    OR (status='failed' AND created_at < now()-make_interval(days=>%s)))"""

# People who accepted an offer and anyone with an open application or upcoming interview are never eligible.
ELIGIBLE = """c.anonymized_at IS NULL AND c.delete_after < current_date
    AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.candidate_id=c.id AND a.step NOT IN ('rejected','withdrawn','offer_rejected','did_not_join'))
    AND NOT EXISTS (SELECT 1 FROM employees e JOIN applications a ON a.id=e.application_id WHERE a.candidate_id=c.id)
    AND NOT EXISTS (SELECT 1 FROM interviews i JOIN applications a ON a.id=i.application_id
        WHERE a.candidate_id=c.id AND i.status='scheduled' AND i.ends_at > now())"""
APPLICATIONS = '(SELECT id FROM applications WHERE candidate_id=%s)'
INTERVIEWS = f'(SELECT id FROM interviews WHERE application_id IN {APPLICATIONS})'
FEEDBACK = f'(SELECT id FROM feedback WHERE interview_id IN {INTERVIEWS})'


def expired_messages(sent_days, failed_days):
    return fetch_one('SELECT COUNT(*) AS n FROM email_outbox WHERE ' + EXPIRED, (sent_days, failed_days))['n']


def stale_queued(days):
    return fetch_one("""SELECT COUNT(*) AS n FROM email_outbox WHERE status='queued'
        AND created_at < now()-make_interval(days=>%s)""", (days,))['n']


def redact_messages(sent_days, failed_days):
    # Keep the row and its dedupe_key: deleting it would allow the same message to be sent again.
    return execute(f'UPDATE email_outbox SET {REDACTED},last_error=NULL WHERE {EXPIRED}', (sent_days, failed_days))


def review_page(limit, offset):
    total = fetch_one(f'SELECT COUNT(*) AS n FROM candidates c WHERE {ELIGIBLE}')['n']
    items = fetch_all(f"""SELECT c.id AS candidate_id,c.full_name,c.delete_after,a.applications,a.last_applied_at,a.application_id
        FROM candidates c CROSS JOIN LATERAL (SELECT COUNT(*) AS applications,MAX(applied_at) AS last_applied_at,
            (ARRAY_AGG(id ORDER BY applied_at DESC,id))[1] AS application_id FROM applications WHERE candidate_id=c.id) a
        WHERE {ELIGIBLE} ORDER BY c.delete_after,c.id LIMIT %s OFFSET %s""", (limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def reviewers():
    return fetch_all("""SELECT u.id AS user_id,u.email FROM users u LEFT JOIN employees e ON e.user_id=u.id
        WHERE u.is_active AND u.role='hr' AND (e.left_on IS NULL OR e.left_on >= current_date)
        AND EXISTS (SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
            WHERE up.user_id=u.id AND p.key='candidates.update') ORDER BY u.id""")


def eligible_candidates(limit):
    return [row['id'] for row in fetch_all(
        f'SELECT c.id FROM candidates c WHERE {ELIGIBLE} ORDER BY c.delete_after,c.id LIMIT %s', (limit,))]


def lock_eligible(candidate_id):
    return fetch_one(f'SELECT c.id FROM candidates c WHERE c.id=%s AND {ELIGIBLE} FOR UPDATE OF c', (candidate_id,)) is not None


def anonymize(candidate_id):
    """Remove personal details and free text. Stages, dates, results and jobs stay for reporting."""
    person = (candidate_id,)
    execute("""UPDATE candidates SET full_name='Removed candidate',email=NULL,phone=NULL,email_enc=NULL,phone_enc=NULL,
        email_hmac=NULL,city=NULL,experience_years=NULL,notice_period_days=NULL,class_10=NULL,class_12=NULL,degree=NULL,
        masters=NULL,skills='[]',anonymized_at=now() WHERE id=%s""", person)
    counts = {'resumes': execute(f'DELETE FROM resumes WHERE application_id IN {APPLICATIONS}', person)}
    counts['summaries'] = execute(f'DELETE FROM ai_summaries WHERE application_id IN {APPLICATIONS}', person)
    counts['screening_calls'] = execute(f"""UPDATE screening_calls SET current_pay=NULL,expected_pay=NULL,notes=NULL,
        other_offers=NULL,reason_for_moving=NULL,current_pay_enc=NULL,expected_pay_enc=NULL,notes_enc=NULL,
        current_pay_variable_enc=NULL,expected_pay_variable_enc=NULL,
        other_offers_enc=NULL,reason_for_moving_enc=NULL,city=NULL,experience_years=NULL,notice_period_days=NULL,
        can_join_from=NULL,willing_to_relocate=NULL,work_mode=NULL WHERE application_id IN {APPLICATIONS}""", person)
    counts['reviews'] = execute(f'UPDATE reviews SET reason=NULL WHERE application_id IN {APPLICATIONS}', person)
    execute(f'UPDATE interview_approvals SET reason=NULL WHERE application_id IN {APPLICATIONS}', person)
    execute(f'UPDATE stage_events SET reason=NULL WHERE application_id IN {APPLICATIONS}', person)
    execute(f'UPDATE interviews SET reschedule_reason=NULL,meeting_link=NULL WHERE application_id IN {APPLICATIONS}', person)
    execute(f'UPDATE interview_changes SET reason=NULL WHERE interview_id IN {INTERVIEWS}', person)
    execute(f"UPDATE feedback_skips SET reason='Removed',decision_reason=NULL WHERE interview_id IN {INTERVIEWS}", person)
    execute(f"""UPDATE feedback_questions_extra SET question='{{}}',
        answer=CASE WHEN answer IS NULL THEN NULL ELSE '""'::jsonb END WHERE feedback_id IN {FEEDBACK}""", person)
    counts['feedback'] = execute(f"""UPDATE feedback SET answers='[]',follow_ups='[]',note=NULL
        WHERE interview_id IN {INTERVIEWS}""", person)
    # A message still waiting must never be sent to someone whose details were removed.
    counts['messages'] = execute(f"""UPDATE email_outbox SET {REDACTED},
        last_error=CASE WHEN status='queued' THEN 'candidate_anonymized' END,
        status=CASE WHEN status='queued' THEN 'failed' ELSE status END
        WHERE redacted_at IS NULL AND application_id IN {APPLICATIONS}""", person)
    return counts
