"""Candidate reads share one scope, including resume content reads."""
from apps.common import permissions as P
from apps.common.authorization import has_permission
from apps.common.db.queries import fetch_all, fetch_one
from apps.common.security import crypto
from apps.common.security.fields import CANDIDATES


def application_scope(actor):
    if has_permission(actor, P.CANDIDATES_READ):
        return 'TRUE', ()
    # Whoever books interviews needs the candidates that are at the interviews.
    return """((%s AND EXISTS (SELECT 1 FROM reviews r JOIN employees re ON re.id=r.reviewer_id
        WHERE r.application_id=a.id AND r.status <> 'withdrawn' AND re.user_id=%s)) OR
        (%s AND EXISTS (SELECT 1 FROM interview_approvals ia JOIN employees ae ON ae.id=ia.approver_id
        WHERE ia.application_id=a.id AND ia.status <> 'withdrawn' AND ae.user_id=%s)) OR
        (%s AND EXISTS (SELECT 1 FROM interviews i JOIN interview_panel ip ON ip.interview_id=i.id
        JOIN employees ie ON ie.id=ip.interviewer_id
        WHERE i.application_id=a.id AND i.status='scheduled' AND ie.user_id=%s)) OR
        (%s AND a.step IN ('schedule_pending','scheduled','feedback_pending','feedback_submitted')))""", (
        has_permission(actor, P.REVIEW), actor.id,
        has_permission(actor, P.REVIEW), actor.id,
        has_permission(actor, P.INTERVIEW), actor.id,
        has_permission(actor, P.INTERVIEWS_READ),
    )


# The booking of the round somebody is at. Once it has ended, "scheduled" reads as "conducted".
BOOKING = " LEFT JOIN interviews bk ON bk.application_id=a.id AND bk.round=a.round AND bk.status='scheduled' "
STEP = "(CASE WHEN a.step='scheduled' AND bk.ends_at<=now() THEN 'conducted' ELSE a.step END)"
SINCE = "(CASE WHEN a.step='scheduled' AND bk.ends_at<=now() THEN bk.ends_at ELSE a.step_since END)"
# Whoever has to act next. HR keeps everybody else, also people who left the process.
HOLDERS = """(CASE WHEN a.step='shortlist_pending' THEN array_remove(ARRAY[rv.reviewer_id],NULL)
    WHEN a.step='approval_pending' THEN array_remove(ARRAY[ap.approver_id],NULL)
    WHEN a.step IN ('scheduled','feedback_pending') AND bk.id IS NOT NULL THEN
        ARRAY(SELECT ip.interviewer_id FROM interview_panel ip WHERE ip.interview_id=bk.id ORDER BY ip.interviewer_id)
    ELSE ARRAY(SELECT u.id FROM users u JOIN user_permissions up ON up.user_id=u.id JOIN permissions p ON p.id=up.permission_id
        WHERE u.id=j.hr_owner_id AND u.is_active AND p.key='candidates.update') END)"""
# What the scope and the filters of a list need, and nothing that is only shown.
MATCHING = f" FROM applications a JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id {BOOKING}"
SELECT = f"""SELECT a.id,a.candidate_id,a.job_id,a.channel,a.referred_by,{STEP} AS step,{SINCE} AS step_since,a.round,a.left_step,
    a.joining_on,a.joined_at,EXISTS(SELECT 1 FROM employees em WHERE em.application_id=a.id) AS has_employee,
    ob.id AS onboarding_id,ob.status AS onboarding_status,a.applied_at,a.updated_at,{HOLDERS} AS holder_ids,rv.reviewer_id,
    oc.outcome AS offer_call,oc.called_at AS offer_called_at,
    oe.status AS offer_email,ap.approver_id,ap.status AS approval,ap.reason AS approval_reason,
    j.title AS job_title,j.version_of,j.version_no,j.hr_owner_id,j.hiring_manager_id,j.status AS job_status,
    j.opened_at AS job_opened_at,j.closed_at AS job_closed_at,j.location AS job_location,j.department_id,d.name AS department_name,
    c.full_name,c.email,c.phone,c.email_enc,c.phone_enc,c.email_hmac,c.city,c.experience_years,c.notice_period_days,
    c.class_10,c.class_12,c.degree,c.masters,ARRAY(SELECT jsonb_array_elements_text(c.skills)) AS skills,
    ac.accepted_at AS consent_at,ac.notice_version AS consent_version,c.delete_after
    FROM applications a JOIN candidates c ON c.id=a.candidate_id
    JOIN jobs j ON j.id=a.job_id JOIN departments d ON d.id=j.department_id
    LEFT JOIN application_consents ac ON ac.application_id=a.id
    LEFT JOIN reviews rv ON rv.application_id=a.id AND rv.status='pending' {BOOKING}
    LEFT JOIN onboardings ob ON ob.application_id=a.id AND ob.status<>'stopped'
    LEFT JOIN LATERAL (SELECT outcome,called_at FROM offer_calls WHERE application_id=a.id ORDER BY id DESC LIMIT 1) oc ON TRUE
    LEFT JOIN LATERAL (SELECT approver_id,status,reason FROM interview_approvals
        WHERE application_id=a.id AND status<>'withdrawn' ORDER BY asked_at DESC,id LIMIT 1) ap ON TRUE
    LEFT JOIN LATERAL (SELECT status FROM email_outbox WHERE application_id=a.id AND dedupe_key LIKE 'offer:%%'
        ORDER BY created_at DESC,id LIMIT 1) oe ON TRUE """


def page(actor, *, search, job_id, department_id, step, channel, limit, offset):
    scope, params = application_scope(actor)
    where = """ WHERE (""" + scope + """)
        AND (%s='' OR strpos(lower(c.full_name),lower(%s))>0
            OR c.email_hmac=%s OR lower(c.email)=lower(%s))
        AND (%s::uuid IS NULL OR a.job_id=%s) AND (%s::uuid IS NULL OR j.department_id=%s)
        AND (%s::text IS NULL OR """ + STEP + """=%s) AND (%s::text IS NULL OR a.channel=%s)"""
    # Encrypted email matches only when the whole address is entered; names still match partially.
    params = (*params, search, search, CANDIDATES.lookup('email', search), search.strip(), job_id, job_id, department_id, department_id, step, step, channel, channel)
    count = fetch_one('SELECT COUNT(*) AS n' + MATCHING + where, params)['n']
    # Finds the people of this page first, so that everything else is only read for them.
    rows = fetch_all(SELECT + ' JOIN (SELECT a.id' + MATCHING + where + """ ORDER BY a.applied_at DESC,a.id LIMIT %s OFFSET %s) shown
        ON shown.id=a.id ORDER BY a.applied_at DESC,a.id""", (*params, limit, offset))
    return dict(items=[CANDIDATES.open(row, id_key='candidate_id') for row in rows], total=count, limit=limit, offset=offset)


def get(actor, application_id):
    scope, params = application_scope(actor)
    return CANDIDATES.open(fetch_one(SELECT + ' WHERE a.id=%s AND (' + scope + ')', (application_id, *params)), id_key='candidate_id')


def resumes(application_id):
    return fetch_all('SELECT id,file_name,mime_type,size_bytes,uploaded_at FROM resumes WHERE application_id=%s ORDER BY uploaded_at,id', (application_id,))


def resume(actor, resume_id):
    scope, params = application_scope(actor)
    row = fetch_one("""SELECT r.id,r.application_id,r.file_name,r.mime_type,r.content_sha256,rc.content,rc.content_enc
        FROM resumes r JOIN resume_contents rc ON rc.resume_id=r.id
        JOIN applications a ON a.id=r.application_id WHERE r.id=%s AND (""" + scope + ')', (resume_id, *params))
    if row and row['content_enc'] is not None:
        row['content'] = crypto.decrypt_bytes(row['content_enc'], table='resume_contents', column='content', row_id=row['id'])
    return row
