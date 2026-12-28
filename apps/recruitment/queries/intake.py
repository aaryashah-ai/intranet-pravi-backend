from apps.common.db.queries import execute, fetch_one


def notice(version, text):
    execute('INSERT INTO recruitment_consent_notices (version,notice_text) VALUES (%s,%s) ON CONFLICT DO NOTHING', (version, text))
    return fetch_one('SELECT notice_text FROM recruitment_consent_notices WHERE version=%s', (version,))


def lock_job(slug):
    return fetch_one("""SELECT j.id,j.status,d.is_active FROM jobs j
        JOIN departments d ON d.id=j.department_id WHERE j.slug=%s FOR UPDATE OF j""", (slug,))


def channel(job_id, tracking_code):
    if tracking_code:
        return fetch_one('SELECT platform,status FROM job_channels WHERE job_id=%s AND tracking_code=%s', (job_id, tracking_code))
    return fetch_one("SELECT platform,status FROM job_channels WHERE job_id=%s AND platform='career_page'", (job_id,))


def find_or_create_candidate(payload, now, delete_after):
    email = payload.email.strip().lower()
    candidate = fetch_one("""INSERT INTO candidates (full_name,email,phone,city,experience_years,
        notice_period_days,class_10,class_12,degree,masters,consent_at,consent_version,delete_after)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (lower(email)) DO NOTHING RETURNING id""",
        (payload.full_name, email, payload.phone, payload.city, payload.experience_years,
         payload.notice_period_days, payload.class_10, payload.class_12, payload.degree, payload.masters,
         now, payload.consent_version, delete_after))
    return candidate or fetch_one('SELECT id FROM candidates WHERE lower(email)=%s FOR UPDATE', (email,))


def create_application(candidate_id, job_id, platform):
    return fetch_one("""INSERT INTO applications (candidate_id,job_id,channel)
        VALUES (%s,%s,%s) ON CONFLICT (candidate_id,job_id) DO NOTHING RETURNING id""", (candidate_id, job_id, platform))


def save_material(application_id, now, version, file_name, mime_type, content):
    execute('INSERT INTO application_consents (application_id,accepted_at,notice_version) VALUES (%s,%s,%s)',
            (application_id, now, version))
    resume = fetch_one("""INSERT INTO resumes (application_id,storage_key,file_name,mime_type,size_bytes)
        VALUES (%s,%s,%s,%s,%s) RETURNING id""",
        (application_id, f'db/resumes/{application_id}', file_name, mime_type, len(content)))
    execute('INSERT INTO resume_contents (resume_id,content) VALUES (%s,%s)', (resume['id'], content))
    execute("""INSERT INTO stage_events (application_id,from_stage,to_stage,changed_by)
        VALUES (%s,NULL,'applied',NULL)""", (application_id,))
