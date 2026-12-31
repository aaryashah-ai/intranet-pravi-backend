"""Counts and lists that no page has. They use the scope of the candidate pages, so nobody sees more than there."""
from apps.common.db.queries import fetch_all
from apps.recruitment.queries.applications import BOOKING, SINCE, STEP, application_scope

LEFT = "('rejected','withdrawn','offer_rejected','did_not_join')"


def by_step(actor, job):
    scope, params = application_scope(actor)
    return fetch_all(f"""SELECT j.id AS job_id,j.title AS job_title,j.version_no,{STEP} AS step,a.round,COUNT(*) AS count,MIN({SINCE}) AS since
        FROM applications a JOIN jobs j ON j.id=a.job_id {BOOKING}
        WHERE ({scope}) AND (%s='' OR strpos(lower(j.title),lower(%s))>0)
        GROUP BY j.id,{STEP},a.round ORDER BY lower(j.title),j.version_no,j.id,COUNT(*) DESC LIMIT 200""", (*params, job, job))


def waiting_longest(actor, job, days, limit):
    scope, params = application_scope(actor)
    return fetch_all(f"""SELECT a.id,c.full_name,j.title AS job_title,{STEP} AS step,a.round,{SINCE} AS since
        FROM applications a JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id {BOOKING}
        WHERE ({scope}) AND (%s='' OR strpos(lower(j.title),lower(%s))>0) AND a.step NOT IN {LEFT} AND a.joined_at IS NULL
        AND {SINCE} < now() - %s * interval '1 day' ORDER BY since,a.id LIMIT %s""", (*params, job, job, days, limit))


def booked(user_id, see_all, first, last):
    """Interviews between two moments. see_all is for people who read every interview."""
    return fetch_all("""SELECT i.id,i.application_id,i.round,i.round_name,i.starts_at,i.ends_at,i.provider,i.meeting_link,i.took_place,
            i.revision,i.status,c.full_name,j.title AS job_title,a.step,a.round AS current_round,
            ARRAY(SELECT u.name FROM interview_panel p JOIN employees e ON e.id=p.interviewer_id JOIN users u ON u.id=e.user_id
                WHERE p.interview_id=i.id ORDER BY p.id) AS interviewers
        FROM interviews i JOIN applications a ON a.id=i.application_id JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id
        WHERE i.status='scheduled' AND i.starts_at>=%s AND i.starts_at<%s AND (%s OR EXISTS (SELECT 1 FROM interview_panel p
            JOIN employees e ON e.id=p.interviewer_id WHERE p.interview_id=i.id AND e.user_id=%s))
        ORDER BY i.starts_at,i.id LIMIT 100""", (first, last, see_all, user_id))


def busy(employee_ids, first, last, exclude=None):
    return fetch_all("""SELECT p.interviewer_id,i.starts_at,i.ends_at FROM interviews i JOIN interview_panel p ON p.interview_id=i.id
        WHERE p.interviewer_id=ANY(%s::uuid[]) AND i.status='scheduled' AND i.starts_at<%s AND i.ends_at>%s
        AND (%s::uuid IS NULL OR i.id<>%s)""", (list(employee_ids), last, first, exclude, exclude))
