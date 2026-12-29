from uuid import uuid4
from ninja.errors import HttpError

from apps.common.authorization import require_permission
from apps.common.services.audit import record_event
from apps.common.services.actors import current_actor
from apps.common.services.messaging import staff_alert
from apps.people.services.common import found, nonnull, today, write_transaction
from apps.recruitment.queries import applications, jobs
from apps.recruitment.queries import workflow as queries
from apps.recruitment.services.commands import once


def audit(actor_id, action, application_id, **values):
    record_event(actor_id=actor_id, action=action, entity='applications', entity_id=application_id,
                 old_value={}, new_value={key: str(value) if value is not None else None for key, value in values.items()})


def transition(application, target, actor_id, reason=None):
    current = application['stage']
    if current == target:
        return
    allowed = {
        'applied': {'in_review', 'on_hold', 'rejected', 'withdrawn'},
        'in_review': {'applied', 'shortlisted', 'on_hold', 'rejected', 'withdrawn'},
        'shortlisted': {'screened', 'interviewing', 'on_hold', 'rejected', 'withdrawn'},
        'screened': {'interviewing', 'on_hold', 'rejected', 'withdrawn'},
        'interviewing': {'offer', 'on_hold', 'rejected', 'withdrawn'},
        'offer': {'hired', 'on_hold', 'rejected', 'withdrawn'},
        'on_hold': {'applied', 'shortlisted', 'screened', 'interviewing', 'offer', 'rejected', 'withdrawn'},
        'rejected': {'on_hold'}, 'withdrawn': {'on_hold'}, 'hired': set(),
    }
    if target not in allowed[current]:
        raise HttpError(409, 'This stage transition is not allowed')
    if target != 'in_review':
        queries.withdraw_pending(application['id'])
    queries.change_stage(application['id'], current, target, actor_id, reason)
    audit(actor_id, 'applications.stage_changed', application['id'], from_stage=current, to_stage=target)
    application['stage'] = target


def get_settings(actor):
    if actor.role != 'super_admin':
        require_permission(actor, 'reviews.assign')
    return queries.settings()


@write_transaction
def patch_settings(actor, changes):
    actor = current_actor(actor)
    if actor.role != 'super_admin':
        raise HttpError(403, 'Only a super admin can change workflow settings')
    nonnull(changes, ('review_hours', 'screening_call'))
    old = queries.settings()
    values = {**old, **changes}
    if values['helper_reviewer_id'] and values['helper_reviewer_id'] == values['main_reviewer_id']:
        raise HttpError(400, 'Main and helper reviewers must differ')
    if values['helper_reviewer_id'] and not values['main_reviewer_id']:
        raise HttpError(400, 'Configure a main reviewer before a helper')
    for key in ('main_reviewer_id', 'helper_reviewer_id'):
        if values[key] and not queries.reviewer(values[key], today()):
            raise HttpError(400, 'Reviewers must be current employees with reviews.do')
    if values != old:
        queries.update_settings(values, actor.id)
        record_event(actor_id=actor.id, action='recruitment.settings_updated', entity='settings',
                     entity_id='singleton', old_value={key: str(old[key]) for key in changes},
                     new_value={key: str(values[key]) for key in changes})
    return values


def assign(application, reviewer, actor_id, batch_id, hours):
    pending = queries.pending(application['id'])
    if pending and pending['reviewer_id'] == reviewer['id']:
        return False
    queries.withdraw_pending(application['id'])
    review = queries.insert_review(application['id'], reviewer['id'], actor_id, batch_id, hours)
    transition(application, 'in_review', actor_id)
    audit(actor_id, 'reviews.assigned', application['id'], review_id=review['id'], reviewer_id=reviewer['id'], batch_id=batch_id)
    staff_alert(key=f"review:{review['id']}:assigned", recipient=reviewer, application_id=application['id'],
                title='Resume review assigned', actor_id=actor_id, review_id=review['id'])
    return True


def auto_assign(application_id):
    """Called inside intake/reopen's existing transaction and shared lock."""
    configuration = queries.settings()
    reviewer = queries.reviewer(configuration['main_reviewer_id'], today()) if configuration['main_reviewer_id'] else None
    if reviewer:
        application = found(queries.lock_application(application_id), 'Application')
        if application['stage'] == 'applied':
            assign(application, reviewer, None, uuid4(), configuration['review_hours'])


@write_transaction
def assign_batch(actor, payload):
    actor = current_actor(actor)
    require_permission(actor, 'reviews.assign')
    values = payload.model_dump()
    def run():
        found(jobs.get(payload.job_id), 'Job')
        main_ids, helper_ids = payload.main_application_ids, payload.helper_application_ids
        all_ids = main_ids + helper_ids
        if len(set(all_ids)) != len(all_ids):
            raise HttpError(400, 'An application must appear exactly once in the split')
        pool = queries.pool(payload.job_id)
        if set(all_ids) != {row['id'] for row in pool}:
            raise HttpError(409, 'The assignment pool changed; refresh and split the complete list')
        if not all_ids:
            raise HttpError(400, 'There are no applications to assign')
        configuration = queries.settings()
        main = queries.reviewer(configuration['main_reviewer_id'], today()) if configuration['main_reviewer_id'] else None
        helper = queries.reviewer(configuration['helper_reviewer_id'], today()) if configuration['helper_reviewer_id'] else None
        if main is None or (helper_ids and helper is None):
            raise HttpError(400, 'Configure eligible main and helper reviewers before assigning')
        batch_id, changed = uuid4(), 0
        for application_id in sorted(all_ids):
            application = queries.lock_application(application_id)
            reviewer = helper if application_id in helper_ids else main
            changed += assign(application, reviewer, actor.id, batch_id, configuration['review_hours'])
        return dict(batch_id=batch_id, assigned=changed, unchanged=len(all_ids)-changed)
    return once(actor, 'assign_batch', payload.request_id, values, run)


@write_transaction
def assign_selected(actor, payload):
    """Give chosen applications to chosen reviewers, leaving the rest of the job's list alone."""
    actor = current_actor(actor)
    require_permission(actor, 'reviews.assign')

    def run():
        chosen = {}
        for share in payload.shares:
            for application_id in share.application_ids:
                if application_id in chosen:
                    raise HttpError(400, 'An application must appear exactly once')
                chosen[application_id] = share.reviewer_id
        if not chosen:
            raise HttpError(400, 'There are no applications to assign')
        if len(chosen) > 500:
            raise HttpError(400, 'Assign at most 500 applications at once')
        reviewers = {reviewer_id: queries.reviewer(reviewer_id, today()) for reviewer_id in set(chosen.values())}
        if None in reviewers.values():
            raise HttpError(400, 'Reviewers must be current employees with reviews.do')
        hours, batch_id, changed = queries.settings()['review_hours'], uuid4(), 0
        for application_id in sorted(chosen):
            application = found(queries.lock_application(application_id), 'Application')
            if application['stage'] not in ('applied', 'in_review'):
                raise HttpError(409, 'An application has moved past review; refresh and choose again')
            changed += assign(application, reviewers[chosen[application_id]], actor.id, batch_id, hours)
        return dict(batch_id=batch_id, assigned=changed, unchanged=len(chosen) - changed)
    return once(actor, 'assign_selected', payload.request_id, payload.model_dump(), run)


@write_transaction
def decide(actor, review_id, payload):
    actor = current_actor(actor)
    require_permission(actor, 'reviews.do')
    review = found(queries.owned_review(review_id, actor.id), 'Review')
    application = found(queries.lock_application(review['application_id']), 'Application')
    def run():
        current = queries.review(review_id)
        if current['status'] != 'pending' or application['stage'] != 'in_review':
            raise HttpError(409, 'This review is no longer pending')
        if (payload.decision == 'other_role') != (payload.suggested_job_id is not None):
            raise HttpError(400, 'Choose another job only for an other_role decision')
        if payload.decision == 'other_role':
            target = found(jobs.get(payload.suggested_job_id), 'Job')
            if target['id'] == application['job_id'] or target['status'] != 'open' or not jobs.department(target['department_id'])['is_active']:
                raise HttpError(400, 'Choose a different open job in an active department')
            if not queries.move_job(application['id'], application['candidate_id'], application['job_id'], target['id'], actor.id):
                raise HttpError(409, 'Candidate already has an application for that job; contact the hiring team')
            audit(actor.id, 'applications.job_moved', application['id'], from_job_id=application['job_id'], to_job_id=target['id'])
        queries.finish_review(review_id, payload.decision, payload.suggested_job_id, payload.reason)
        target_stage = 'rejected' if payload.decision == 'not_shortlist' else 'shortlisted'
        transition(application, target_stage, actor.id, payload.reason)
        if target_stage == 'shortlisted' and not queries.settings()['screening_call']:
            transition(application, 'interviewing', actor.id)
        audit(actor.id, 'reviews.decided', application['id'], review_id=review_id, decision=payload.decision)
        return {'review_id': str(review_id)}
    once(actor, f'decide:{review_id}', payload.request_id, payload.model_dump(), run, application['id'])
    return queries.review(review_id)


@write_transaction
def manual_stage(actor, application_id, payload):
    actor = current_actor(actor)
    require_permission(actor, 'candidates.manage')
    application = found(queries.lock_application(application_id), 'Application')
    def run():
        if application['stage'] in ('interviewing', 'offer', 'hired'):
            raise HttpError(409, 'Use the interview or hiring workflow for this stage')
        transition(application, payload.stage, actor.id, payload.reason)
        if payload.stage == 'applied':
            auto_assign(application_id)
        return dict(application_id=str(application_id), stage=queries.lock_application(application_id)['stage'])
    return once(actor, f'stage:{application_id}', payload.request_id, payload.model_dump(), run, application_id)


def get_history(actor, application_id):
    row = found(applications.get(actor, application_id), 'Application')
    history = queries.history(application_id)
    history['original_job_id'] = history['job_moves'][0]['from_job_id'] if history['job_moves'] else row['job_id']
    return history


@write_transaction
def remind_overdue(limit=100):
    processed = 0
    for review in queries.overdue(limit):
        recipients = {str(row['user_id']): row for row in queries.hr_recipients()}
        reviewer = queries.reviewer(review['reviewer_id'], today())
        if reviewer:
            recipients[str(reviewer['user_id'])] = reviewer
        if not recipients:
            continue
        for recipient in recipients.values():
            staff_alert(key=f"review:{review['id']}:late:{recipient['user_id']}", recipient=recipient,
                        application_id=review['application_id'], title='Resume review overdue', review_id=review['id'])
        queries.mark_reminded(review['id'])
        processed += 1
    return processed
