"""Work that waits for one person, counted from the steps candidates are at."""
from apps.common.db.queries import fetch_all
from apps.recruitment.queries.applications import BOOKING, SINCE, STEP

JOB = """j.id AS job_id,j.title AS job_title,j.version_no,
    (SELECT COUNT(*) FROM jobs v WHERE COALESCE(v.version_of,v.id)=COALESCE(j.version_of,j.id)) AS versions"""


def grouped(kind, joins='', where='TRUE', params=(), interview='NULL::uuid', since=SINCE):
    """One line per kind, job version, step and round. It names the candidate waiting longest."""
    return fetch_all(f"""SELECT line.*,{JOB} FROM (
        SELECT kind,job_id,step,round,COUNT(*) AS count,MIN(since) AS since,
            (array_agg(application_id ORDER BY since,application_id))[1] AS application_id,
            (array_agg(candidate_name ORDER BY since,application_id))[1] AS candidate_name,
            (array_agg(interview_id ORDER BY since,application_id))[1] AS interview_id
        FROM (SELECT {kind} AS kind,a.job_id,{STEP} AS step,CASE WHEN a.step IN ('schedule_pending','scheduled',
                'feedback_pending','feedback_submitted') THEN a.round END AS round,{since} AS since,
                a.id AS application_id,c.full_name AS candidate_name,{interview} AS interview_id
            FROM applications a JOIN jobs j ON j.id=a.job_id JOIN candidates c ON c.id=a.candidate_id {BOOKING} {joins}
            WHERE {where}) people GROUP BY kind,job_id,step,round) line JOIN jobs j ON j.id=line.job_id""", params)


# HR in charge of the job. When that is nobody, or somebody who can no longer do the work, it is all of HR.
OWNED = """(j.hr_owner_id=%s OR (EXISTS (SELECT 1 FROM users me WHERE me.id=%s AND me.role='hr') AND NOT EXISTS (
    SELECT 1 FROM users u JOIN user_permissions up ON up.user_id=u.id JOIN permissions p ON p.id=up.permission_id
    WHERE u.id=j.hr_owner_id AND u.is_active AND p.key='candidates.update')))"""

HR_KIND = """CASE a.step WHEN 'applied' THEN 'applied' WHEN 'screened' THEN 'screened' WHEN 'feedback_submitted' THEN 'decide'
    WHEN 'call_pending' THEN 'offer_call' WHEN 'called' THEN 'offer_email' WHEN 'on_hold' THEN 'on_hold' WHEN 'accepted' THEN 'joining'
    WHEN 'screening_pending' THEN CASE WHEN sc.outcome='call_back' THEN 'callback' ELSE 'screening' END
    WHEN 'offer_sent' THEN CASE WHEN oe.status='failed' THEN 'offer_email_failed' ELSE 'offer_answer' END END"""


def for_hr(user_id, end_of_today, today, *, starts_onboarding):
    """Candidates the HR in charge has to move on. starts_onboarding: accepted offers without an onboarding have their own line."""
    return grouped(HR_KIND, """
        LEFT JOIN LATERAL (SELECT outcome,callback_at FROM screening_calls WHERE application_id=a.id
            ORDER BY called_at DESC,id DESC LIMIT 1) sc ON a.step='screening_pending'
        LEFT JOIN LATERAL (SELECT status FROM email_outbox WHERE application_id=a.id AND dedupe_key LIKE 'offer:%%'
            ORDER BY created_at DESC,id LIMIT 1) oe ON a.step='offer_sent'""", f"""
        a.step IN ('applied','screening_pending','screened','feedback_submitted','call_pending','called','offer_sent','on_hold','accepted')
        AND (sc.outcome IS DISTINCT FROM 'call_back' OR sc.callback_at<=%s)
        AND (a.step<>'accepted' OR (a.joined_at IS NULL AND (a.joining_on IS NULL OR a.joining_on<=%s)
            AND (NOT %s OR EXISTS (SELECT 1 FROM onboardings ob WHERE ob.application_id=a.id AND ob.status<>'stopped'))))
        AND {OWNED}""",
        (end_of_today, today, starts_onboarding, user_id, user_id),
        since="CASE WHEN sc.outcome='call_back' THEN sc.callback_at ELSE a.step_since END")


def to_shortlist(user_id):
    return grouped("'shortlist'", """JOIN reviews r ON r.application_id=a.id AND r.status='pending'
        JOIN employees e ON e.id=r.reviewer_id""", "a.step='shortlist_pending' AND e.user_id=%s", (user_id,),
        since='r.assigned_at')


def to_approve(user_id):
    return grouped("'approval'", """JOIN interview_approvals ia ON ia.application_id=a.id AND ia.status='pending'
        JOIN employees e ON e.id=ia.approver_id""", "a.step='approval_pending' AND e.user_id=%s", (user_id,),
        since='ia.asked_at')


def to_schedule(user_id):
    """HR books for the jobs they are in charge of. Other people with the permission book for every job."""
    return grouped("'schedule'", where=f"""a.step='schedule_pending' AND ({OWNED}
        OR NOT EXISTS (SELECT 1 FROM users me WHERE me.id=%s AND me.role='hr'))""", params=(user_id, user_id, user_id))


def interviews(user_id, until):
    """One line per interview, because each has its own time and its own form."""
    return fetch_all(f"""SELECT CASE WHEN a.step='feedback_pending' THEN 'feedback' WHEN bk.ends_at<=now() THEN 'confirm'
            ELSE 'interview' END AS kind,{JOB},{STEP} AS step,a.round,1 AS count,
            CASE WHEN a.step='feedback_pending' THEN a.step_since WHEN bk.ends_at<=now() THEN bk.ends_at ELSE bk.starts_at END AS since,
            a.id AS application_id,c.full_name AS candidate_name,bk.id AS interview_id
        FROM applications a JOIN jobs j ON j.id=a.job_id JOIN candidates c ON c.id=a.candidate_id {BOOKING}
        JOIN interview_panel ip ON ip.interview_id=bk.id JOIN employees e ON e.id=ip.interviewer_id
        WHERE a.step IN ('scheduled','feedback_pending') AND e.user_id=%s AND bk.starts_at<=%s""", (user_id, until))


def skip_requests(user_id):
    # Nobody decides about their own panel.
    return grouped("'skip_request'", """JOIN feedback_skips s ON s.interview_id=bk.id AND s.status='pending'""", """
        a.step IN ('scheduled','feedback_pending') AND s.asked_by<>%s AND NOT EXISTS (SELECT 1 FROM interview_panel ip
            JOIN employees e ON e.id=ip.interviewer_id WHERE ip.interview_id=bk.id AND e.user_id=%s)""",
        (user_id, user_id), interview='bk.id', since='s.requested_at')


def postings(user_id):
    return fetch_all(f"""SELECT 'posting' AS kind,{JOB},NULL AS step,NULL AS round,COUNT(jc.id) AS count,j.created_at AS since,
            NULL AS application_id,NULL AS candidate_name,NULL AS interview_id
        FROM job_channels jc JOIN jobs j ON j.id=jc.job_id JOIN departments d ON d.id=j.department_id
        WHERE jc.status='to_post' AND j.status='open' AND d.is_active AND {OWNED}
        GROUP BY j.id""", (user_id, user_id))
