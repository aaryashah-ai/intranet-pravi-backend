import hashlib

from apps.common.db.queries import execute, fetch_one
from apps.common.security import crypto
from apps.recruitment.queries import candidates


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
    values = {**payload.model_dump(), 'email': payload.email.strip().lower()}
    return (candidates.create(values, delete_after, consent_at=now, consent_version=payload.consent_version)
            or candidates.find(values['email']))


def create_application(candidate_id, job_id, platform):
    return fetch_one("""INSERT INTO applications (candidate_id,job_id,channel)
        VALUES (%s,%s,%s) ON CONFLICT (candidate_id,job_id) DO NOTHING RETURNING id""", (candidate_id, job_id, platform))


def save_material(application_id, now, version, file_name, mime_type, content):
    execute('INSERT INTO application_consents (application_id,accepted_at,notice_version) VALUES (%s,%s,%s)',
            (application_id, now, version))
    save_resume(application_id, file_name, mime_type, content)
    execute("""INSERT INTO stage_events (application_id,from_stage,to_stage,changed_by)
        VALUES (%s,NULL,'applied',NULL)""", (application_id,))


def save_resume(application_id, file_name, mime_type, content):
    resume = fetch_one("""INSERT INTO resumes (application_id,storage_key,file_name,mime_type,size_bytes,content_sha256)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
        (application_id, f'db/resumes/{application_id}', file_name, mime_type, len(content),
         hashlib.sha256(content).hexdigest()))
    execute('INSERT INTO resume_contents (resume_id,content_enc) VALUES (%s,%s)', (resume['id'],
            crypto.encrypt_bytes(content, table='resume_contents', column='content', row_id=resume['id'])))
