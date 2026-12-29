"""Candidate reads share one scope, including resume content reads."""
from apps.common.authorization import has_permission
from apps.common.db.queries import fetch_all, fetch_one
from apps.common.security import crypto
from apps.common.security.fields import CANDIDATES


def application_scope(actor):
    if has_permission(actor, 'candidates.manage'):
        return 'TRUE', ()
    return """((%s AND EXISTS (SELECT 1 FROM reviews r JOIN employees re ON re.id=r.reviewer_id
        WHERE r.application_id=a.id AND r.status <> 'withdrawn' AND re.user_id=%s)) OR
        (%s AND EXISTS (SELECT 1 FROM interviews i JOIN interview_panel ip ON ip.interview_id=i.id
        JOIN employees ie ON ie.id=ip.interviewer_id
        WHERE i.application_id=a.id AND i.status='scheduled' AND ie.user_id=%s)))""", (
        has_permission(actor, 'reviews.do'), actor.id,
        has_permission(actor, 'interviews.take'), actor.id,
    )


SELECT = """SELECT a.id,a.candidate_id,a.job_id,a.channel,a.stage,a.applied_at,a.updated_at,
    j.title AS job_title,j.department_id,d.name AS department_name,
    c.full_name,c.email,c.phone,c.email_enc,c.phone_enc,c.email_hmac,c.city,c.experience_years,c.notice_period_days,
    c.class_10,c.class_12,c.degree,c.masters,
    ac.accepted_at AS consent_at,ac.notice_version AS consent_version,c.delete_after
    FROM applications a JOIN candidates c ON c.id=a.candidate_id
    JOIN jobs j ON j.id=a.job_id JOIN departments d ON d.id=j.department_id
    LEFT JOIN application_consents ac ON ac.application_id=a.id """


def page(actor, *, search, job_id, department_id, stage, channel, limit, offset):
    scope, params = application_scope(actor)
    where = """ WHERE (""" + scope + """)
        AND (%s='' OR strpos(lower(c.full_name),lower(%s))>0
            OR c.email_hmac=%s OR lower(c.email)=lower(%s))
        AND (%s::uuid IS NULL OR a.job_id=%s) AND (%s::uuid IS NULL OR j.department_id=%s)
        AND (%s::text IS NULL OR a.stage=%s) AND (%s::text IS NULL OR a.channel=%s)"""
    # Encrypted email matches only when the whole address is entered; names still match partially.
    params = (*params, search, search, CANDIDATES.lookup('email', search), search.strip(), job_id, job_id, department_id, department_id, stage, stage, channel, channel)
    count = fetch_one('SELECT COUNT(*) AS n FROM (' + SELECT + where + ') scoped', params)['n']
    rows = fetch_all(SELECT + where + ' ORDER BY a.applied_at DESC,a.id LIMIT %s OFFSET %s', (*params, limit, offset))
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
