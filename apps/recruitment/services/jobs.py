import secrets
from urllib.parse import urlsplit
from ninja.errors import HttpError
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.services.audit import record_event
from apps.people.services.common import found, nonnull, today, write_transaction
from apps.recruitment.queries import interviews, jobs, workflow


def validate_references(values, old=None):
    if old is None or values['department_id'] != old['department_id'] or values['status'] == 'open':
        department = found(jobs.department(values['department_id']), 'Department')
        if not department['is_active']:
            raise HttpError(400, 'Choose an active department')
    manager = values.get('hiring_manager_id')
    if manager and (old is None or manager != old['hiring_manager_id']):
        if not jobs.current_employee(manager, today()):
            raise HttpError(400, 'Choose a current employee as hiring manager')
    owner = values.get('hr_owner_id')
    if owner and (old is None or owner != old['hr_owner_id']) and not jobs.hr_owner(owner):
        raise HttpError(400, 'Choose an HR person who manages candidates')
    # Resumes go to the manager, so an open job needs one who can shortlist. Jobs opened earlier are left alone.
    opening = values['status'] == 'open' and (old is None or old['status'] != 'open' or manager != old['hiring_manager_id'])
    if opening and not (manager and workflow.reviewer(manager, today())):
        raise HttpError(400, 'Choose a manager who may review candidates before opening the job')


def audit(actor, entity, entity_id, old, new):
    changed = sorted(key for key in new if new[key] != old.get(key))
    if old and not changed:
        return
    safe = {'department_id', 'hiring_manager_id', 'hr_owner_id', 'version_of', 'version_no', 'status', 'platform'}
    def metadata(values):
        return {key: str(values[key]) if values[key] is not None else None for key in changed if key in safe and key in values}
    record_event(actor_id=actor.id, action=f"{entity}.{'updated' if old else 'created'}", entity=entity,
                 entity_id=entity_id, old_value=metadata(old),
                 new_value={'changed_fields': changed, **metadata(new)})


@write_transaction
def create(actor, values):
    return add(actor, values)


@write_transaction
def create_version(actor, job_id, values):
    """Open the same job again. Earlier versions keep their own postings and candidates. The feedback forms are copied."""
    require_permission(actor, P.JOBS_CREATE)
    job = found(jobs.get(job_id), 'Job')
    first = job['version_of'] or job['id']
    new = add(actor, {**values, 'version_of': first, 'version_no': jobs.last_version(first) + 1})
    interviews.copy_job_forms(job_id, new['id'], actor.id)
    return new


def add(actor, values):
    require_permission(actor, P.JOBS_CREATE)
    if not values.get('hr_owner_id') and actor.role == 'hr' and jobs.hr_owner(actor.id):
        values = {**values, 'hr_owner_id': actor.id}
    validate_references(values)
    job_id = jobs.create(actor.id, values)
    for platform in ('career_page', 'linkedin', 'indeed'):
        jobs.add_channel(job_id, platform, secrets.token_urlsafe(24))
    audit(actor, 'jobs', job_id, {}, values)
    return jobs.get(job_id)


@write_transaction
def patch(actor, job_id, changes):
    require_permission(actor, P.JOBS_READ)
    old = found(jobs.get(job_id), 'Job')
    nonnull(changes, ('title', 'department_id', 'location', 'description', 'status'))
    # Closing a job, and opening a closed one again, is removing it. Everything else is changing it.
    closing = 'status' in changes and changes['status'] != old['status'] and 'closed' in (changes['status'], old['status'])
    if closing:
        require_permission(actor, P.JOBS_DELETE)
    if not closing or any(key != 'status' and value != old.get(key) for key, value in changes.items()):
        require_permission(actor, P.JOBS_UPDATE)
    values = {**old, **changes}
    validate_references(values, old)
    jobs.update(job_id, values)
    audit(actor, 'jobs', job_id, old, changes)
    return jobs.get(job_id)


@write_transaction
def patch_channel(actor, job_id, platform, changes):
    require_permission(actor, P.JOBS_UPDATE)
    job = found(jobs.get(job_id), 'Job')
    old = found(next((row for row in jobs.channels(job_id) if row['platform'] == platform), None), 'Channel')
    nonnull(changes, ('status',))
    values = {**old, **changes}
    if values['posting_url']:
        try:
            url = urlsplit(values['posting_url'])
            url.port
        except ValueError as exc:
            raise HttpError(400, 'Invalid posting URL') from exc
        if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password:
            raise HttpError(400, 'Posting URL must be an HTTP(S) address without credentials')
    if values['status'] == 'live':
        if job['status'] != 'open':
            raise HttpError(400, 'Open the job before publishing a channel')
        validate_references(job)
    jobs.update_channel(job_id, platform, values['status'], values['posting_url'], actor.id)
    audit(actor, 'job_channels', old['id'], old, changes)
    return next(row for row in jobs.channels(job_id) if row['platform'] == platform)
