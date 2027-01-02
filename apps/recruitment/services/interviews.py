"""Interview workflow. Every write uses the same graph lock as people and accounts."""
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError
from apps.common import permissions as P
from apps.common.authorization import has_permission, require_permission
from apps.common.queries import messaging
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.common.services.messaging import staff_alert, web_address
from apps.people.services.common import found, write_transaction
from apps.recruitment.integrations import zoom
from apps.recruitment.queries import automatic_emails, interview_sync, interviews as q, jobs, workflow
from apps.recruitment.services.automatic_emails import compose, day, feedback_block
from apps.recruitment.services.commands import once
from apps.recruitment.services.workflow import audit, transition

LOCAL = ZoneInfo('Asia/Kolkata')
AGREEMENT = ('Strongly Agree', 'Agree', 'Disagree', 'Strongly Disagree', 'Skipped')


def super_admin(actor):
    if actor.role != 'super_admin':
        raise HttpError(403, 'Only a super admin can perform this action')


def own_panel(actor, interview):
    return has_permission(actor, P.INTERVIEW) and any(p['user_id'] == actor.id for p in q.panel(interview['id']))


def sees_all(actor):
    # HR reads every interview, also without the permission to book or cancel one.
    return has_permission(actor, P.INTERVIEWS_READ) or has_permission(actor, P.CANDIDATES_READ)


def scoped(actor, interview_id):
    interview = found(q.get(interview_id), 'Interview')
    if not (sees_all(actor) or own_panel(actor, interview)):
        raise HttpError(404, 'Interview not found')
    return interview


def active(interview):
    if interview['status'] != 'scheduled':
        raise HttpError(409, 'Interview is cancelled')


def valid_times(starts_at, ends_at):
    if timezone.is_naive(starts_at) or timezone.is_naive(ends_at):
        raise HttpError(400, 'Include a timezone offset in interview times')
    if starts_at <= timezone.now() or not starts_at < ends_at <= starts_at + timedelta(hours=12):
        raise HttpError(400, 'Choose a future interview lasting at most 12 hours')


def zoom_capacity(provider, starts_at, ends_at, exclude=None):
    # One licensed host can only run a limited number of meetings at the same time.
    if (provider == 'zoom' and zoom.configured()
            and interview_sync.zoom_overlaps(starts_at, ends_at, exclude) >= settings.ZOOM_MAX_CONCURRENT_MEETINGS):
        raise HttpError(409, 'The company Zoom host is already booked at this time')


def choose_panel(ids):
    if len(set(ids)) != len(ids):
        raise HttpError(400, 'Panel members must differ')
    return [found(q.employee(employee_id), 'Eligible interviewer') for employee_id in ids]


def needs_feedback(panel):
    return any(person['role'] != 'super_admin' for person in panel)


def done(interview):
    return not interview['feedback_required'] or q.feedback(interview['id']) is not None or bool(q.excused(interview['id']))


def configuration(actor):
    if not any(has_permission(actor, p) for p in (P.INTERVIEWS_READ, P.CANDIDATES_READ, P.FEEDBACK_FORMS_READ, P.INTERVIEW)) and actor.role != 'super_admin':
        raise HttpError(403, 'Permission denied')
    return q.configuration()


def settings_snapshot(configuration):
    # Round names and question wording are company settings, never candidate data.
    return {'rounds':configuration['rounds'],'reminder_time':configuration['reminder_time'].isoformat()}


@write_transaction
def configure(actor, payload):
    actor = current_actor(actor)
    super_admin(actor)
    old = q.configuration()
    q.configure(payload, actor.id)
    new = q.configuration()
    record_event(actor_id=actor.id,action='interviews.workflow_configured',entity='settings',
                 entity_id='singleton',old_value=settings_snapshot(old),new_value=settings_snapshot(new))
    return new


def unique_questions(questions):
    ids = [question.id for question in questions]
    if len(ids) != len(set(ids)):
        raise HttpError(400, 'Question IDs must be unique')


@write_transaction
def edit_questions(actor, position, payload):
    actor = current_actor(actor)
    require_permission(actor, P.FEEDBACK_FORMS_UPDATE)
    old = found(q.round_config(position), 'Round')
    unique_questions(payload.questions)
    # Only the super admin may rename rounds; forms editors only change questions.
    q.update_questions(position,[question.model_dump(mode='json') for question in payload.questions],actor.id)
    record_event(actor_id=actor.id,action='interviews.questions_updated',entity='interview_rounds',
                 entity_id=str(old['id']),old_value={'round':position,'questions':old['questions']},
                 new_value={'round':position,'questions':q.round_config(position)['questions']})
    return q.configuration()


def job_rounds(job_id):
    """The form of every round of a job: its own one, or else the standard one."""
    own = q.job_forms(job_id)
    return [{**r,'questions':own.get(r['position'],r['questions']),'own':r['position'] in own} for r in q.configuration()['rounds']]


def job_forms(actor, job_id):
    require_permission(actor, P.FEEDBACK_FORMS_READ)
    found(jobs.get(job_id), 'Job')
    return job_rounds(job_id)


@write_transaction
def edit_job_form(actor, job_id, position, payload=None):
    """Without a payload the round goes back to the standard form. Booked interviews keep their questions."""
    actor = current_actor(actor)
    require_permission(actor, P.FEEDBACK_FORMS_UPDATE)
    found(jobs.get(job_id), 'Job')
    found(q.round_config(position), 'Round')
    old = q.job_forms(job_id).get(position)
    new = None
    if payload:
        unique_questions(payload.questions)
        new = [question.model_dump(mode='json') for question in payload.questions]
        q.save_job_form(job_id,position,new,actor.id)
    else:
        q.drop_job_form(job_id,position)
    if old != new:
        record_event(actor_id=actor.id,action='jobs.feedback_form_updated',entity='jobs',entity_id=job_id,
                     old_value={'round':position,'questions':old},new_value={'round':position,'questions':new})
    return job_rounds(job_id)


def queue_change(interview, actor, action):
    key = f"interview:{interview['id']}:{interview['revision']}"
    recipients = {p['user_id']: p for p in q.panel(interview['id'])}
    scheduler = q.scheduler(interview['scheduled_by'])
    if scheduler:
        recipients[scheduler['user_id']] = scheduler
    for recipient in recipients.values():
        staff_alert(key=f"{key}:{recipient['user_id']}", recipient=recipient,application_id=interview['application_id'],
                    title=f'Interview {action}',actor_id=actor.id,
                    round=interview['round'],when=interview['starts_at'],email=False)
    # The saved row is also the calendar work item: sync_interviews applies its latest revision to the same
    # provider event. Only then do the emails go out (interview_emails.tell), so they always have the link.


def round_form(job_id, position):
    """A round without its own form uses the last one that was set up."""
    rounds = job_rounds(job_id)
    if not rounds:
        raise HttpError(409,'Set up a feedback form before scheduling')
    if position<=len(rounds):
        return rounds[position-1]
    return {**rounds[-1],'name':f'Round {position}'}


@write_transaction
def schedule(actor, application_id, payload):
    actor = current_actor(actor)
    require_permission(actor, P.INTERVIEWS_CREATE)
    application = found(workflow.lock_application(application_id), 'Application')
    def run():
        if application['step'] != 'schedule_pending' or application['round'] != payload.round:
            raise HttpError(409, 'This candidate is not waiting for this interview round to be scheduled')
        valid_times(payload.starts_at,payload.ends_at)
        panel = choose_panel(payload.panel_ids)
        form = round_form(application['job_id'],payload.round)
        if q.conflict(payload.panel_ids,payload.starts_at,payload.ends_at):
            raise HttpError(409, 'An interviewer already has an overlapping interview')
        zoom_capacity(panel[0]['meeting_provider'],payload.starts_at,payload.ends_at)
        interview = q.insert(application_id,payload,form,payload.feedback_needed and needs_feedback(panel),panel[0]['meeting_provider'],actor.id)
        q.change(interview,actor.id,'scheduled')
        transition(application,'scheduled',actor.id)
        audit(actor.id,'interviews.scheduled',application_id,interview_id=interview['id'],round=payload.round,
              feedback_needed=interview['feedback_required'])
        queue_change(interview,actor,'scheduled')
        return {'id':str(interview['id'])}
    result = once(actor,f'interview.schedule:{application_id}',payload.request_id,payload.model_dump(),run,application_id)
    return detail(actor,result['id'])


def detail(actor, interview_id):
    interview = scoped(actor,interview_id)
    # Provider IDs stay private to integration workers.
    return {key:value for key,value in interview.items() if key not in ('calendar_event_id','zoom_meeting_id')} | {
        'panel_ids':[p['id'] for p in q.panel(interview_id)],'feedback_complete':done(interview),
        'history':q.history(interview_id),
        'emails':automatic_emails.history(interview_id) if sees_all(actor) else []}


def list_interviews(actor, application_id):
    if not (sees_all(actor) or has_permission(actor,P.INTERVIEW)):
        raise HttpError(403,'Permission denied')
    return [detail(actor,i['id']) for i in q.for_application(application_id)
            if sees_all(actor) or own_panel(actor,i)]


def list_rounds(actor, limit, offset):
    """What lists show about the interviews of many candidates: the same facts, and the same limits on who may read
    them, as the single interview, its feedback and its requests. Nobody's answers are in it."""
    if not (sees_all(actor) or has_permission(actor,P.INTERVIEW)):
        raise HttpError(403,'Permission denied')
    takes = has_permission(actor,P.INTERVIEW)
    decides = has_permission(actor,P.CONFIDENTIAL_READ)
    total,rounds = q.listed(actor,sees_all(actor),limit,offset)
    skips,access = defaultdict(list),defaultdict(list)
    for skip in q.skips_of([r['id'] for r in rounds]):
        skips[skip['interview_id']].append(skip)
    for row in q.access_of([r['feedback']['id'] for r in rounds if r['feedback'] and r['feedback']['confidential']]):
        access[str(row['feedback_id'])].append(row)
    employee = q.own_employee(actor.id)
    for r in rounds:
        mine,feedback = r.pop('mine') and takes,r.pop('feedback')
        asked,requests = access[feedback['id']] if feedback else [],skips[r['id']]
        granted = employee and any(a['manager_id']==employee['id'] and a['status']=='granted' for a in asked)
        # The rule of read_feedback. Whoever gets here sees every interview, or only their own.
        readable = feedback and (not feedback['confidential'] or mine or decides or actor.role=='super_admin'
                                 or (granted and q.manager_on_application(r['application_id'],employee['id'])))
        complete = bool(not r['feedback_required'] or feedback or any(s['status'] in ('approved','excused') for s in requests))
        r.update(feedback_complete=complete,skip=requests[-1] if requests else None,
                 result=feedback['result'] if readable else None,confidential=feedback['confidential'] if readable else None,
                 access=asked if decides else [],
                 # The form is for the interviewer who still has to fill it in.
                 form_snapshot=r['form_snapshot'] if mine and not complete else [])
    return dict(items=rounds,total=total,limit=limit,offset=offset)


@write_transaction
def update_time(actor, interview_id, payload, cancel=False):
    actor = current_actor(actor)
    if cancel:
        require_permission(actor, P.INTERVIEWS_DELETE)
    elif not has_permission(actor, P.CANDIDATES_UPDATE):
        require_permission(actor, P.INTERVIEWS_UPDATE)
    interview = scoped(actor,interview_id)
    def run():
        removed = []
        active(interview)
        application = found(workflow.lock_application(interview['application_id']), 'Application')
        current = application['step']=='scheduled' and application['round']==interview['round']
        # An older appointment must still be removable from calendars, but only a current one can move.
        if interview['took_place'] is not None or not (cancel or current):
            raise HttpError(409,'This interview can no longer be changed')
        if payload.expected_revision != interview['revision']:
            raise HttpError(409,'Interview changed; refresh before saving')
        if q.feedback(interview_id):
            raise HttpError(409,'An interview with submitted feedback cannot be moved or cancelled')
        later = [i for i in q.for_application(interview['application_id']) if i['status']=='scheduled' and i['round']>interview['round']]
        if later:
            raise HttpError(409,'Cancel later rounds first')
        if cancel:
            q.cancel(interview_id)
            if current:
                transition(application,'schedule_pending',actor.id,payload.reason)
        else:
            valid_times(payload.starts_at,payload.ends_at)
            previous = [i for i in q.for_application(interview['application_id']) if i['status']=='scheduled' and i['round']<interview['round']]
            if any(i['ends_at']>payload.starts_at for i in previous):
                raise HttpError(409,'Interview overlaps an earlier round')
            before = q.panel(interview_id)
            changed = payload.panel_ids is not None and set(payload.panel_ids) != {p['id'] for p in before}
            panel = choose_panel(payload.panel_ids) if changed else before
            if q.conflict([p['id'] for p in panel],payload.starts_at,payload.ends_at,interview_id):
                raise HttpError(409,'An interviewer already has an overlapping interview')
            zoom_capacity(interview['provider'],payload.starts_at,payload.ends_at,interview_id)
            q.reschedule(interview_id,payload)
            if changed:
                # The meeting itself stays the same, so its provider does too.
                q.replace_panel(interview_id,payload.panel_ids)
                removed = [p for p in before if p['id'] not in payload.panel_ids]
            wanted = payload.feedback_needed
            if wanted is None:  # A panel of only super admins needs no feedback, which says nothing about the next one.
                wanted = interview['feedback_required'] or not needs_feedback(before)
            q.require_feedback(interview_id,wanted and needs_feedback(panel))
        new = q.get(interview_id)
        action = 'cancelled' if cancel else 'rescheduled'
        q.change(new,actor.id,action,payload.reason,interview)
        audit(actor.id,f'interviews.{action}',interview['application_id'],interview_id=interview_id,revision=new['revision'],
              feedback_needed=new['feedback_required'])
        queue_change(new,actor,action)
        for person in removed:
            staff_alert(key=f"interview:{interview_id}:{new['revision']}:{person['user_id']}",recipient=person,
                        application_id=interview['application_id'],title='You no longer take this interview',actor_id=actor.id,
                        round=interview['round'],when=interview['starts_at'],email=False)
        return {'id':str(interview_id)}
    once(actor,f'interview.change:{interview_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])
    return detail(actor,interview_id)


@write_transaction
def confirm(actor, interview_id, payload):
    """The interviewer says whether the interview happened. If it did not, it has to be booked again."""
    actor = current_actor(actor)
    interview = scoped(actor,interview_id)
    if not (own_panel(actor,interview) or has_permission(actor, P.INTERVIEWS_UPDATE)):
        raise HttpError(403,'Only an interviewer or a scheduler can confirm an interview')
    def run():
        active(interview)
        application = found(workflow.lock_application(interview['application_id']),'Application')
        if interview['took_place'] is not None or application['step']!='scheduled' or application['round']!=interview['round']:
            raise HttpError(409,'This interview is already confirmed')
        if timezone.now()<interview['ends_at']:
            raise HttpError(409,'Confirm the interview after it ends')
        q.confirm(interview_id,payload.took_place,actor.id)
        audit(actor.id,'interviews.confirmed',interview['application_id'],interview_id=interview_id,took_place=payload.took_place)
        if payload.took_place:
            transition(application,'feedback_submitted' if done(interview) else 'feedback_pending',actor.id)
        else:
            q.decline_pending(interview_id,actor.id)
            q.cancel(interview_id)
            q.change(q.get(interview_id),actor.id,'not_held',payload.reason,interview)
            transition(application,'schedule_pending',actor.id,payload.reason)
        return {'id':str(interview_id)}
    once(actor,f'interview.confirm:{interview_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])
    return detail(actor,interview_id)


def feedback_finished(interview, actor_id):
    """Feedback was given or excused, so HR decides next."""
    application = workflow.lock_application(interview['application_id'])
    if application['step']=='feedback_pending' and application['round']==interview['round']:
        transition(application,'feedback_submitted',actor_id)


def validate_answer(question,value):
    valid = {'rating':type(value) is int and 1<=value<=5,
             'yes_no':type(value) is bool,'agreement':value in AGREEMENT,
             'written':isinstance(value,str) and bool(value.strip())}
    if not valid[question['kind']]:
        raise HttpError(400,'Answer does not match the question type (ratings are 1 to 5)')


@write_transaction
def submit(actor, interview_id, payload):
    actor = current_actor(actor)
    interview = scoped(actor,interview_id)
    if not own_panel(actor,interview):
        raise HttpError(403,'Only an assigned interviewer can submit feedback')
    def run():
        active(interview)
        if not interview['took_place']:
            raise HttpError(409,'Confirm that the interview took place first')
        if q.feedback(interview_id) or q.excused(interview_id):
            raise HttpError(409,'Feedback is already submitted or excused')
        questions = {str(item['id']):item for item in interview['form_snapshot']}
        answers = {str(item.question_id):item.value for item in payload.answers}
        if len(answers)!=len(payload.answers) or set(answers)!=set(questions):
            raise HttpError(400,'Answer every saved question exactly once')
        for key,value in answers.items():
            validate_answer(questions[key],value)
        result = q.submit(interview_id,q.own_employee(actor.id)['id'],payload)
        audit(actor.id,'feedback.submitted',interview['application_id'],feedback_id=result['id'],interview_id=interview_id)
        feedback_finished(interview,actor.id)
        return {'id':str(result['id'])}
    once(actor,f'feedback.submit:{interview_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])
    return read_feedback(actor,interview_id)


def read_feedback(actor, interview_id):
    interview = found(q.get(interview_id),'Interview')
    feedback = found(q.feedback(interview_id),'Feedback')
    employee = q.own_employee(actor.id)
    panel = own_panel(actor,interview)
    privileged = actor.role=='super_admin' or has_permission(actor, P.CONFIDENTIAL_READ)
    manager = employee and q.manager_on_application(interview['application_id'],employee['id'])
    grant = q.access(feedback['id'],employee['id']) if manager else None
    if feedback['confidential']:
        allowed = panel or privileged or (grant and grant['status']=='granted')
    else:
        # Later assigned interviewers see earlier nonconfidential rounds.
        later_panel = any(i['round']>=interview['round'] and i['status']=='scheduled' and own_panel(actor,i)
                          for i in q.for_application(interview['application_id']))
        allowed = panel or privileged or sees_all(actor) or manager or later_panel
    if not allowed:
        raise HttpError(404,'Feedback not found')
    return feedback | {'questions':interview['form_snapshot'],'additional_answers':q.extras(feedback['id'])}


@write_transaction
def confidential(actor, interview_id, payload):
    actor = current_actor(actor)
    interview = found(q.get(interview_id),'Interview')
    feedback = found(q.feedback(interview_id),'Feedback')
    if not (own_panel(actor,interview) or has_permission(actor, P.CONFIDENTIAL_UPDATE) or actor.role=='super_admin'):
        raise HttpError(403,'Permission denied')
    q.set_confidential(feedback['id'],payload.confidential)
    audit(actor.id,'feedback.confidentiality_changed',interview['application_id'],feedback_id=feedback['id'],confidential=payload.confidential)
    return {'id':feedback['id'],'confidential':payload.confidential}


@write_transaction
def request_skip(actor, interview_id, payload):
    actor = current_actor(actor)
    interview = scoped(actor,interview_id)
    if not own_panel(actor,interview):
        raise HttpError(403,'Only panel members can request a skip')
    def run():
        active(interview)
        if done(interview):
            raise HttpError(409,'Feedback is already complete or optional')
        if any(s['status']=='pending' for s in q.skips(interview_id)):
            raise HttpError(409,'A skip request is already pending')
        result = q.request_skip(interview_id,actor.id,payload.reason)
        for recipient in q.decision_recipients(super_only=True):
            staff_alert(key=f"skip:{result['id']}:{recipient['user_id']}",recipient=recipient,
                        application_id=interview['application_id'],title=f'{actor.name} asks to skip feedback',actor_id=actor.id,
                        round=interview['round'],when=interview['starts_at'])
        audit(actor.id,'feedback.skip_requested',interview['application_id'],skip_id=result['id'])
        return {'id':str(result['id'])}
    return once(actor,f'skip.request:{interview_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])


@write_transaction
def decide_skip(actor, skip_id, payload):
    actor = current_actor(actor)
    super_admin(actor)
    skip = found(q.skip(skip_id),'Skip request')
    interview = found(q.get(skip['interview_id']),'Interview')
    if skip['asked_by']==actor.id or any(p['user_id']==actor.id for p in q.panel(interview['id'])):
        raise HttpError(403,'You cannot decide your own skip request')
    def run():
        active(interview)
        if skip['status']!='pending' or done(interview):
            raise HttpError(409,'Skip request is no longer pending')
        q.decide_skip(skip_id,'approved' if payload.approve else 'declined',actor.id)
        # Store the decision reason separately from the applicant reason.
        q.skip_reason(skip_id,payload.reason)
        audit(actor.id,'feedback.skip_decided',interview['application_id'],skip_id=skip_id,approved=payload.approve)
        if payload.approve:
            feedback_finished(interview,actor.id)
        for recipient in q.panel(interview['id']):
            staff_alert(key=f"skip:{skip_id}:decided:{recipient['user_id']}",recipient=recipient,
                        application_id=interview['application_id'],actor_id=actor.id,
                        title='You can skip the feedback' if payload.approve else 'Your feedback is still needed',
                        round=interview['round'],when=interview['starts_at'])
        return {'id':str(skip_id)}
    once(actor,f'skip.decide:{skip_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])
    return q.skip(skip_id)


@write_transaction
def excuse(actor, interview_id, payload):
    actor = current_actor(actor)
    super_admin(actor)
    interview = found(q.get(interview_id),'Interview')
    if any(p['user_id']==actor.id for p in q.panel(interview_id)):
        raise HttpError(403,'A super admin cannot excuse their own panel')
    def run():
        active(interview)
        if done(interview):
            raise HttpError(409,'Feedback is already complete or optional')
        q.decline_pending(interview_id,actor.id)
        result = q.request_skip(interview_id,actor.id,payload.reason)
        q.decide_skip(result['id'],'excused',actor.id)
        audit(actor.id,'feedback.excused',interview['application_id'],skip_id=result['id'])
        feedback_finished(interview,actor.id)
        return {'id':str(result['id'])}
    return once(actor,f'skip.excuse:{interview_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])


def skip_history(actor, interview_id):
    interview = scoped(actor,interview_id)
    return q.skips(interview_id)


def pending_skips(actor, limit=100, offset=0):
    super_admin(actor)
    return q.pending_skips(limit,offset)


def access_list(actor, interview_id):
    require_permission(actor, P.CONFIDENTIAL_READ)
    feedback = found(q.feedback(interview_id),'Feedback')
    return q.access_list(feedback['id'])


@write_transaction
def access(actor, interview_id, payload=None):
    actor = current_actor(actor)
    interview = found(q.get(interview_id),'Interview')
    feedback = found(q.feedback(interview_id),'Feedback')
    if payload:
        require_permission(actor,P.CONFIDENTIAL_UPDATE)
        manager_id,status,decider = payload.manager_id,payload.status,actor.id
    else:
        employee = found(q.own_employee(actor.id),'Employee')
        manager_id,status,decider = employee['id'],'pending',None
    found(q.manager_on_application(interview['application_id'],manager_id),'Manager on this application')
    old = q.access(feedback['id'],manager_id)
    if not payload and old and old['status'] in ('pending','granted'):
        return {'id':old['id'],'status':old['status']}
    result = q.set_access(feedback['id'],manager_id,status,decider)
    if not payload:
        for recipient in q.decision_recipients():
            staff_alert(key=f"access:{result['id']}:{recipient['user_id']}:{old['status'] if old else 'new'}",recipient=recipient,
                        application_id=interview['application_id'],title=f'{actor.name} asks to read confidential feedback',actor_id=actor.id,
                        round=interview['round'],when=interview['starts_at'])
    audit(actor.id,'feedback.access_changed',interview['application_id'],feedback_id=feedback['id'],manager_id=manager_id,status=status)
    return result


@write_transaction
def request_extra(actor, interview_id, payload):
    actor = current_actor(actor)
    require_permission(actor,P.FEEDBACK_FORMS_UPDATE)
    feedback = read_feedback(actor,interview_id)
    interview = q.get(interview_id)
    def run():
        if str(payload.question.id) in {str(question['id']) for question in feedback['questions']} or any(
            str(e['question']['id'])==str(payload.question.id) for e in feedback['additional_answers']):
            raise HttpError(409,'Question already exists on this form')
        # The new question is also available on the next scheduled form of this round.
        job_id = workflow.lock_application(interview['application_id'])['job_id']
        config = next((r for r in job_rounds(job_id) if r['position']==interview['round']),None)
        if config:
            existing = next((question for question in config['questions'] if str(question['id'])==str(payload.question.id)),None)
            question = payload.question.model_dump(mode='json')
            if existing and existing!=question:
                raise HttpError(409,'Question differs from the current round configuration')
            if not existing:
                if len(config['questions'])>=50:
                    raise HttpError(409,'Round already contains the maximum number of questions')
                questions = [*config['questions'],question]
                if config['own']:
                    q.save_job_form(job_id,interview['round'],questions,actor.id)
                else:
                    q.update_questions(interview['round'],questions,actor.id)
        result = q.request_extra(feedback['id'],payload.question,actor.id)
        for recipient in q.panel(interview_id):
            staff_alert(key=f"feedback.extra:{result['id']}:{recipient['user_id']}",recipient=recipient,
                        application_id=interview['application_id'],title='One more feedback question for you',actor_id=actor.id,
                        round=interview['round'],when=interview['starts_at'])
        audit(actor.id,'feedback.extra_requested',interview['application_id'],extra_id=result['id'])
        return {'id':str(result['id'])}
    return once(actor,f'feedback.extra:{interview_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])


@write_transaction
def answer_extra(actor, extra_id, payload):
    actor = current_actor(actor)
    extra = found(q.extra(extra_id),'Additional question')
    feedback = found(q.feedback_reference(extra['feedback_id']),'Feedback')
    interview = scoped(actor,feedback['interview_id'])
    if not own_panel(actor,interview):
        raise HttpError(403,'Only panel members can answer')
    def run():
        if extra['answered_at']:
            raise HttpError(409,'This additional question is already answered')
        validate_answer(extra['question'],payload.value)
        q.answer_extra(extra_id,payload.value,q.own_employee(actor.id)['id'])
        audit(actor.id,'feedback.extra_answered',interview['application_id'],extra_id=extra_id)
        return {'id':str(extra_id)}
    return once(actor,f'feedback.extra.answer:{extra_id}',payload.request_id,payload.model_dump(),run,interview['application_id'])


@write_transaction
def reminder_due(now):
    """The reminder time of today, or None before it and on days off."""
    if now.weekday()>=5 or q.holiday(now.date()):
        return None
    due = datetime.combine(now.date(),q.configuration()['reminder_time'],LOCAL)
    return due if now>=due else None


def overdue_list(rows, link, label):
    return feedback_block([(r['full_name'],f"{r['job_title']}, {r['round_name']}",f"{day(r['starts_at'])}, with {r['interviewers']}",
                            web_address(link(r))) for r in rows],label)


def candidate_page(row):
    return f"/recruitment/applications/{row['application_id']}"


@transaction.atomic
def alert_job_owners():
    """An email to the manager of each job, and one to its HR owner, about interviews without feedback for the hours
    set for them. Each hears of an interview once."""
    now = timezone.now().astimezone(LOCAL)
    if not reminder_due(now):
        return 0
    hours, count = workflow.settings(), 0
    # A manager may not open candidates, so their button goes to the start of hiring.
    for level,field,link,label in (('manager','hiring_manager_id',lambda row: '/recruitment','Open hiring'),
                                   ('hr','hr_owner_id',candidate_page,'See candidate')):
        after = hours[f'feedback_{level}_hours']
        if after is None:
            continue
        grouped = defaultdict(list)
        for row in q.overdue_feedback(now-timedelta(hours=after),level):
            if row[field]:
                grouped[row[field]].append(row)
        for person in q.job_people(level,list(grouped)):
            rows = grouped[person['key']]
            message = compose(f'feedback_overdue_{level}',{'recipient_name':person['name'],'pending_count':str(len(rows)),
                'hours':str(after),'portal_link':web_address('/recruitment'),'feedback_list':overdue_list(rows,link,label)})
            if message is None:
                break
            ids = [str(r['id']) for r in rows]
            messaging.enqueue(dedupe_key=f"feedback.{level}:{person['user_id']}:{now.isoformat()}",application_id=None,created_by=None,
                channel='email',to_email=person['email'],cc_emails=[],**message,data={'kind':'feedback_overdue','interview_ids':ids})
            q.feedback_alerted(ids,now,level)
            count += len(rows)
    return count


@transaction.atomic
def alert_admins():
    """One email to the super admin, with the other admins in copy, about interviews without feedback for the hours set
    for them. Each is told once."""
    now = timezone.now().astimezone(LOCAL)
    after = workflow.settings()['feedback_admin_hours']
    if after is None or not reminder_due(now):
        return 0
    rows = q.overdue_feedback(now-timedelta(hours=after))
    people = q.admins() if rows else []
    if not people or people[0]['role']!='super_admin':
        return 0
    first,*others = people
    message = compose('feedback_overdue_admin',{'recipient_name':first['name'],'pending_count':str(len(rows)),'hours':str(after),
        'portal_link':web_address('/recruitment'),'feedback_list':overdue_list(rows,candidate_page,'See candidate')})
    if message is None:
        return 0
    ids = [str(r['id']) for r in rows]
    messaging.enqueue(dedupe_key=f'feedback.overdue:{now.isoformat()}:{ids[0]}',application_id=None,created_by=None,channel='email',
        to_email=first['email'],cc_emails=[p['email'] for p in others],**message,data={'kind':'feedback_overdue','interview_ids':ids})
    q.feedback_alerted(ids,now)
    return len(rows)


def remind_missing():
    now = timezone.now().astimezone(LOCAL)
    due = reminder_due(now)
    if not due:
        return 0
    grouped = defaultdict(list)
    # An interview that ends later today is for tomorrow morning, also when this runs late.
    for row in q.reminder_rows(ended_by=due):
        grouped[(row['user_id'],row['email'])].append(row)
    count = 0
    for (user_id,email), rows in grouped.items():
        message = compose('feedback_interviewer',{'recipient_name':rows[0]['name'],'pending_count':str(len(rows)),
            'portal_link':web_address('/recruitment'),'feedback_list':feedback_block([
                (r['full_name'],f"{r['job_title']}, {r['round_name']}",day(r['starts_at']),
                 web_address(f"/recruitment/interviews/{r['id']}/feedback")) for r in rows])})
        if message is None:
            return 0
        result = messaging.enqueue(dedupe_key=f'feedback.digest:{now.date()}:{user_id}',application_id=None,
            created_by=None,channel='email',to_email=email,**message,
            data={'kind':'feedback_digest','user_id':str(user_id),'interview_ids':[str(r['id']) for r in rows]})
        count += result is not None
    return count
