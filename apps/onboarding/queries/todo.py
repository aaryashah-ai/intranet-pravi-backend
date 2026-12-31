"""Onboarding work that waits for HR."""
from apps.common.db.queries import fetch_all

HAS_FILE = 'EXISTS (SELECT 1 FROM onboarding_files f WHERE f.answer_id=x.id AND f.removed_at IS NULL)'


def lines(user_id, stands_in, practice, today):
    """One line per kind of work. It names whoever waits longest. stands_in: this person also does the work of HR people who left."""
    return fetch_all(f"""SELECT kind,COUNT(*) AS count,MIN(since) AS since,(array_agg(id ORDER BY since,id))[1] AS onboarding_id,
            (array_agg(full_name ORDER BY since,id))[1] AS candidate_name,(array_agg(job_title ORDER BY since,id))[1] AS job_title
        FROM (SELECT o.id,o.full_name,o.job_title,
                CASE WHEN o.status='needs_help' THEN 'onboarding_help' WHEN o.status='to_verify' THEN 'onboarding_verify'
                    WHEN o.status IN ('sent','sent_back') AND o.due_on<%(today)s THEN 'onboarding_late'
                    WHEN late.to_check IS NOT NULL THEN 'onboarding_document' WHEN late.missing IS NOT NULL THEN 'onboarding_missing' END AS kind,
                COALESCE(CASE o.status WHEN 'needs_help' THEN o.next_attempt_at WHEN 'to_verify' THEN o.submitted_at
                    WHEN 'done' THEN COALESCE(late.to_check,late.missing) ELSE o.due_on::timestamptz END,o.created_at) AS since
            FROM onboardings o LEFT JOIN users l ON l.onboarding_id=o.id
            LEFT JOIN LATERAL (SELECT MIN(x.changed_at) FILTER (WHERE x.state='open' AND {HAS_FILE}) AS to_check,
                    MIN(COALESCE(x.later_on::timestamptz,x.changed_at,o.done_at)) FILTER (WHERE x.is_required AND NOT {HAS_FILE}
                        AND COALESCE(x.later_on<%(today)s,true)) AS missing
                FROM onboarding_answers x WHERE x.onboarding_id=o.id AND x.kind='file') late ON o.status='done' AND l.is_active
            WHERE o.is_practice=%(practice)s AND o.status NOT IN ('creating','stopped') AND (o.hr_id=%(me)s OR (%(stands_in)s AND NOT EXISTS (
                SELECT 1 FROM users u JOIN user_permissions up ON up.user_id=u.id JOIN permissions p ON p.id=up.permission_id
                WHERE u.id=o.hr_id AND u.is_active AND p.key='onboarding.manage')))) work
        WHERE kind IS NOT NULL GROUP BY kind""", {'today': today, 'me': user_id, 'stands_in': stands_in, 'practice': practice})


def to_start(user_id, owned):
    """Accepted offers nobody has started the onboarding of. owned is the rule of the ATS for who looks after a job."""
    return fetch_all(f"""SELECT 'onboarding_start' AS kind,COUNT(*) AS count,MIN(a.step_since) AS since,
            (array_agg(a.id ORDER BY a.step_since,a.id))[1] AS application_id,
            (array_agg(c.full_name ORDER BY a.step_since,a.id))[1] AS candidate_name,(array_agg(j.title ORDER BY a.step_since,a.id))[1] AS job_title
        FROM applications a JOIN jobs j ON j.id=a.job_id JOIN candidates c ON c.id=a.candidate_id
        WHERE a.step='accepted' AND a.joined_at IS NULL AND NOT EXISTS (SELECT 1 FROM employees e WHERE e.application_id=a.id)
        AND NOT EXISTS (SELECT 1 FROM onboardings o WHERE o.application_id=a.id AND o.status<>'stopped') AND {owned} HAVING COUNT(*)>0""",
        (user_id, user_id))
