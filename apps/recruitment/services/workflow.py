from uuid import uuid4
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.services.audit import record_event
from apps.common.services.actors import current_actor
from apps.common.services.messaging import staff_alert
from apps.people.services.common import found, nonnull, today, write_transaction
from apps.recruitment.queries import applications, jobs
from apps.recruitment.queries import workflow as queries
from apps.recruitment.services.commands import once
from apps.recruitment.steps import BY_HAND, CLOSED, INTERVIEW, MAX_ROUNDS, NEXT


def audit(actor_id, action, application_id, **values):
    record_event(actor_id=actor_id, action=action, entity='applications', entity_id=application_id,
                 old_value={}, new_value={key: str(value) if value is not None else None for key, value in values.items()})


def transition(application, target, actor_id, reason=None, round=None, restore=False):
    """Move one locked application to its next step. Every change of step goes through here."""
    current = application['step']
    if not restore and target not in NEXT[current]:
        raise HttpError(409, 'This candidate cannot move to that step')
    if target != 'shortlist_pending':
        queries.withdraw_pending(application['id'])
    if target != 'approval_pending':
        queries.withdraw_approval(application['id'])
    round = round if round is not None else application['round']
    left_step = current if target in CLOSED else None
    queries.change_step(application['id'], current, target, actor_id, reason, round, left_step)
    audit(actor_id, 'applications.step_changed', application['id'], from_step=current, to_step=target, round=round)
    application.update(step=target, round=round, left_step=left_step)


def get_settings(actor):
    if actor.role != 'super_admin':
        require_permission(actor, P.ASSIGN_REVIEWS)
    return queries.settings()


@write_transaction
def patch_settings(actor, changes):
    actor = current_actor(actor)
    if actor.role != 'super_admin':
        raise HttpError(403, 'Only a super admin can change workflow settings')
    nonnull(changes, ('review_hours',))
    old = queries.settings()
    values = {**old, **changes}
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
    if application['step'] != 'shortlist_pending':
        transition(application, 'shortlist_pending', actor_id, restore=application['step'] in CLOSED)
    audit(actor_id, 'reviews.assigned', application['id'], review_id=review['id'], reviewer_id=reviewer['id'], batch_id=batch_id)
    staff_alert(key=f"review:{review['id']}:assigned", recipient=reviewer, application_id=application['id'],
                title='Resume to review', actor_id=actor_id, review_id=review['id'])
    return True


@write_transaction
def assign_selected(actor, payload):
    """Give chosen applications to chosen reviewers, leaving the rest of the job's list alone."""
    actor = current_actor(actor)
    require_permission(actor, P.ASSIGN_REVIEWS)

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
            raise HttpError(400, 'Choose a current employee who may review candidates')
        hours, batch_id, changed = queries.settings()['review_hours'], uuid4(), 0
        for application_id in sorted(chosen):
            application = found(queries.lock_application(application_id), 'Application')
            if application['step'] not in ('applied', 'shortlist_pending'):
                raise HttpError(409, 'An application has moved past shortlisting; refresh and choose again')
            changed += assign(application, reviewers[chosen[application_id]], actor.id, batch_id, hours)
        return dict(batch_id=batch_id, assigned=changed, unchanged=len(chosen) - changed)
    return once(actor, 'assign_selected', payload.request_id, payload.model_dump(), run)


@write_transaction
def decide(actor, review_id, payload):
    actor = current_actor(actor)
    require_permission(actor, P.REVIEW)
    review = found(queries.owned_review(review_id, actor.id), 'Review')
    application = found(queries.lock_application(review['application_id']), 'Application')
    def run():
        current = queries.review(review_id)
        if current['status'] != 'pending' or application['step'] != 'shortlist_pending':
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
        if payload.decision == 'not_shortlist':
            transition(application, 'rejected', actor.id, payload.reason)
        else:
            transition(application, 'shortlisted', actor.id, payload.reason)
            transition(application, 'screening_pending', actor.id)
        audit(actor.id, 'reviews.decided', application['id'], review_id=review_id, decision=payload.decision)
        return {'review_id': str(review_id)}
    once(actor, f'decide:{review_id}', payload.request_id, payload.model_dump(), run, application['id'])
    return queries.review(review_id)


def ask_approval(application, approver, actor_id):
    """Ask one person whether this candidate may be interviewed. Asking somebody else replaces the question."""
    pending = queries.pending_approval(application['id'])
    if pending and pending['approver_id'] == approver['id']:
        return False
    queries.withdraw_approval(application['id'])
    approval = queries.insert_approval(application['id'], approver['id'], actor_id)
    if application['step'] != 'approval_pending':
        transition(application, 'approval_pending', actor_id, restore=application['step'] in CLOSED)
    audit(actor_id, 'approvals.asked', application['id'], approval_id=approval['id'], approver_id=approver['id'])
    staff_alert(key=f"approval:{approval['id']}:asked", recipient=approver, application_id=application['id'],
                title='Interview approval needed', actor_id=actor_id)
    return True


def eligible_approver(employee_id):
    approver = queries.reviewer(employee_id, today())
    if approver is None:
        raise HttpError(400, 'Choose a current employee who may review candidates')
    return approver


@write_transaction
def request_approval(actor, payload):
    """Send screened candidates to the person who approves the interview, or change that person."""
    actor = current_actor(actor)
    require_permission(actor, P.CANDIDATES_UPDATE)

    def run():
        if len(set(payload.application_ids)) != len(payload.application_ids):
            raise HttpError(400, 'An application must appear exactly once')
        approver = eligible_approver(payload.approver_id)
        asked = 0
        for application_id in sorted(payload.application_ids):
            application = found(queries.lock_application(application_id), 'Application')
            if application['step'] not in ('screened', 'approval_pending'):
                raise HttpError(409, 'Someone already moved this candidate; refresh the page')
            asked += ask_approval(application, approver, actor.id)
        return {'moved': asked}
    return once(actor, 'request_approval', payload.request_id, payload.model_dump(), run)


@write_transaction
def decide_approval(actor, application_id, payload):
    """Yes sends the candidate to be scheduled. No sends them back to HR, with the reason."""
    actor = current_actor(actor)
    require_permission(actor, P.REVIEW)
    application = found(queries.lock_application(application_id), 'Application')

    def run():
        approval = queries.pending_approval(application_id)
        if application['step'] != 'approval_pending' or not approval:
            raise HttpError(409, 'This candidate is not waiting for an approval')
        if not queries.owns_employee(actor.id, approval['approver_id']):
            raise HttpError(403, 'Only the person who was asked can answer')
        yes = payload.decision == 'approved'
        if not yes and not payload.reason:
            raise HttpError(400, 'Say why, so that HR knows what to do next')
        queries.finish_approval(approval['id'], payload.decision, payload.reason)
        transition(application, 'schedule_pending' if yes else 'screened', actor.id, payload.reason, 1 if yes else None)
        audit(actor.id, 'approvals.decided', application_id, approval_id=approval['id'], decision=payload.decision)
        asked_by = queries.account(approval['asked_by'])
        if asked_by:
            staff_alert(key=f"approval:{approval['id']}:decided", recipient=asked_by, application_id=application_id,
                        title='Interview approved' if yes else 'Interview not approved', actor_id=actor.id)
        return {'step': application['step']}
    # Somebody who may not see the candidate learns nothing about them.
    if not applications.get(actor, application_id):
        raise HttpError(404, 'Application not found')
    return once(actor, f'approval:{application_id}', payload.request_id, payload.model_dump(), run, application_id)


def bring_back(application, actor_id, reason):
    """Return somebody who was rejected or withdrew to the step they left."""
    step = application['left_step']
    if step == 'shortlist_pending':
        # The same person looks again. Without them, HR sends the resume to somebody else.
        last = queries.last_reviewer(application['id'])
        reviewer = queries.reviewer(last, today()) if last else None
        if reviewer:
            assign(application, reviewer, actor_id, uuid4(), queries.settings()['review_hours'])
            return
        step = 'applied'
    if step == 'approval_pending':
        last = queries.last_approver(application['id'])
        approver = queries.reviewer(last, today()) if last else None
        if approver:
            ask_approval(application, approver, actor_id)
            return
        step = 'screened'
    if step == 'scheduled' and not queries.booked(application['id'], application['round']):
        step = 'schedule_pending'
    transition(application, step, actor_id, reason, restore=True)


def next_round(application):
    """Where "schedule next round" leads: a booking that is still open first, otherwise one round further."""
    if application['step'] == 'on_hold':
        if application['round'] is None:
            return 'schedule_pending', 1
        if queries.unfinished(application['id'], application['round']):
            return 'scheduled', application['round']
    if application['round'] >= MAX_ROUNDS:
        raise HttpError(409, f'A candidate can have at most {MAX_ROUNDS} interview rounds')
    return 'schedule_pending', application['round'] + 1


@write_transaction
def move(actor, payload):
    """Move one or many candidates that are all at the same step. All of them move, or none."""
    actor = current_actor(actor)
    require_permission(actor, P.CANDIDATES_UPDATE)

    def run():
        if len(set(payload.application_ids)) != len(payload.application_ids):
            raise HttpError(400, 'An application must appear exactly once')
        for application_id in sorted(payload.application_ids):
            application = found(queries.lock_application(application_id), 'Application')
            if application['step'] != payload.from_step or (
                    payload.round is not None and payload.from_step in INTERVIEW and application['round'] != payload.round):
                raise HttpError(409, 'Someone already moved this candidate; refresh the page')
            if payload.to == 'back':
                if application['step'] not in CLOSED:
                    raise HttpError(409, 'Only a rejected or withdrawn candidate can be brought back')
                bring_back(application, actor.id, payload.reason)
                continue
            if payload.to not in BY_HAND.get(application['step'], ()):
                raise HttpError(409, 'This candidate cannot move to that step')
            step, round = next_round(application) if payload.to == 'schedule_pending' else (payload.to, None)
            transition(application, step, actor.id, payload.reason, round)
        return {'moved': len(payload.application_ids)}
    return once(actor, 'move', payload.request_id, payload.model_dump(), run)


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
                        application_id=review['application_id'], title='Resume review is late', review_id=review['id'])
        queries.mark_reminded(review['id'])
        processed += 1
    return processed
