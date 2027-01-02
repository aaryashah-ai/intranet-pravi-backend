import json
from datetime import datetime, timedelta, timezone as dt_timezone
from uuid import uuid4
import pytest
from django.utils import timezone
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.services import interviews as service

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


def post(client,path,payload=None):
    return client.post(BASE+path,{'request_id':str(uuid4()),**(payload or {})},content_type='application/json')


def make_panel(staff,role='employee',permissions=None):
    actor,client = staff(role=role,permissions=permissions if permissions is not None else {'interviews.take'})
    employee = fetch_one("INSERT INTO employees(user_id,job_title,joined_on) VALUES (%s,'Engineer','2020-01-01') RETURNING id",(actor.id,))['id']
    return actor,client,employee


def to_schedule(application,round=1):
    execute("UPDATE applications SET step='schedule_pending',round=%s WHERE id=%s",(round,application['id']))


def step(application):
    return fetch_one('SELECT step FROM applications WHERE id=%s',(application['id'],))['step']


@pytest.fixture
def setup_interviews(admin,staff,submit):
    people = [make_panel(staff),make_panel(staff)]
    question = {'id':str(uuid4()),'label':'Technical ability','kind':'rating'}
    config = {'rounds':[{'name':'Technical','questions':[question]},{'name':'Culture','questions':[]}],'reminder_time':'09:00'}
    response = admin[1].put(BASE+'settings/interviews/',config,content_type='application/json')
    assert response.status_code==200,response.content
    job,application = submit()
    to_schedule(application)
    return {'panel':people,'question':question,'job':job,'application':application,'config':config}


def booking(data,**values):
    start = timezone.now()+timedelta(days=1+values.get('round',1))
    return {'round':1,'panel_ids':[str(p[2]) for p in data['panel']],
            'starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat(),**values}


def next_round(admin,data):
    return post(admin[1],'moves/',{'application_ids':[str(data['application']['id'])],
                                               'from_step':'feedback_submitted','to':'schedule_pending'})


def schedule(admin,data,**values):
    if values.get('round',1)>1:
        assert next_round(admin,data).status_code==200
    response = post(admin[1],f"applications/{data['application']['id']}/interviews/",booking(data,**values))
    assert response.status_code==201,response.content
    return response.json()


def finish(interview):
    execute("UPDATE interviews SET starts_at=now()-interval '2 hours',ends_at=now()-interval '1 hour' WHERE id=%s",(interview['id'],))


def feedback(data,**values):
    return {'answers':[{'question_id':data['question']['id'],'value':4}], 'note':'Synthetic private feedback', 'result':'cleared',**values}


def confirm(data,interview,took_place=True,**values):
    return post(data['panel'][0][1],f"interviews/{interview['id']}/confirm/",{'took_place':took_place,**values})


def send_feedback(data,interview,**values):
    confirm(data,interview)  # Refused when it is confirmed already or has not ended.
    return post(data['panel'][0][1],f"interviews/{interview['id']}/feedback/",feedback(data,**values))


def test_schedule_snapshot_retry_history_and_private_provider_ids(setup_interviews,admin):
    data=setup_interviews
    payload={'request_id':str(uuid4()),**booking(data)}
    path=f"applications/{data['application']['id']}/interviews/"
    response=post(admin[1],path,payload)
    assert response.status_code==201,response.content
    interview=response.json()
    assert post(admin[1],path,payload).json()==interview
    assert len(interview['panel_ids'])==2 and interview['integration_status']=='pending'
    assert interview['meeting_link'] is None and 'calendar_event_id' not in interview
    assert interview['history'][0]['action']=='scheduled'
    assert interview['form_snapshot']==[data['question']]
    assert step(data['application'])=='scheduled'
    data['config']['rounds'][0]['name']='New name'
    data['config']['rounds'][0]['questions']=[]
    assert admin[1].put(BASE+'settings/interviews/',data['config'],content_type='application/json').status_code==200
    saved=admin[1].get(BASE+f"interviews/{interview['id']}/").json()
    assert saved['round_name']=='Technical' and saved['form_snapshot']==[data['question']]
    assert fetch_one('SELECT COUNT(*) AS n FROM interviews')['n']==1
    assert post(admin[1],path,{**payload,'round':2}).status_code==409


@pytest.mark.parametrize('changes,status',[
    ({'round':2},409),({'round':6},409),({'panel_ids':[]},422),
    ({'starts_at':'2020-01-01T10:00:00Z'},400),({'starts_at':'2027-01-01T10:00:00'},400),
    ({'panel_ids':[str(uuid4())]},404),({'actor_id':str(uuid4())},422),
])
def test_schedule_validation(setup_interviews,admin,changes,status):
    data=setup_interviews
    response=post(admin[1],f"applications/{data['application']['id']}/interviews/",booking(data,**changes))
    assert response.status_code==status,response.content
    assert fetch_one('SELECT COUNT(*) AS n FROM interviews')['n']==0


def test_duplicate_panel_and_ineligible_employee(setup_interviews,admin):
    data=setup_interviews
    path=f"applications/{data['application']['id']}/interviews/"
    assert post(admin[1],path,booking(data,panel_ids=[str(data['panel'][0][2])]*2)).status_code==400
    execute('DELETE FROM user_permissions WHERE user_id=%s',(data['panel'][0][0].id,))
    assert post(admin[1],path,booking(data)).status_code==404


def test_reschedule_cancel_versioning_reason_and_same_provider_event(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data)
    execute("UPDATE interviews SET calendar_event_id='stable',zoom_meeting_id='stable-zoom' WHERE id=%s",(interview['id'],))
    values=booking(data)
    payload={'request_id':str(uuid4()),'starts_at':values['starts_at'],'ends_at':values['ends_at'],'reason':'Candidate asked for later','expected_revision':1}
    path=f"interviews/{interview['id']}/reschedule/"
    assert post(admin[1],path,{k:v for k,v in payload.items() if k!='reason'}).status_code==422
    response=post(admin[1],path,payload)
    assert response.status_code==200,response.content
    assert response.json()['revision']==2
    assert post(admin[1],path,payload).status_code==200
    assert post(admin[1],path,{**payload,'request_id':str(uuid4())}).status_code==409
    saved=fetch_one('SELECT calendar_event_id,zoom_meeting_id FROM interviews')
    assert saved=={'calendar_event_id':'stable','zoom_meeting_id':'stable-zoom'}
    response=post(admin[1],f"interviews/{interview['id']}/cancel/",{'reason':'Candidate unavailable','expected_revision':2})
    assert response.status_code==200 and response.json()['status']=='cancelled'
    assert [r['action'] for r in response.json()['history']]==['scheduled','rescheduled','cancelled']
    assert post(admin[1],path,{**payload,'expected_revision':3,'request_id':str(uuid4())}).status_code==409
    replacement=schedule(admin,data)
    assert replacement['id']!=interview['id']


def test_only_panel_can_submit_one_shared_form_and_gates_next_round(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    assert send_feedback(data,interview).status_code==409
    assert post(admin[1],f"applications/{data['application']['id']}/interviews/",booking(data,round=2)).status_code==409
    finish(interview)
    payload={'request_id':str(uuid4()),**feedback(data)}
    path=f"interviews/{interview['id']}/feedback/"
    assert post(data['panel'][0][1],path,payload).status_code==409  # Not confirmed yet.
    assert confirm(data,interview).status_code==200
    assert step(data['application'])=='feedback_pending'
    assert post(admin[1],path,payload).status_code==403
    stranger=make_panel(staff)
    assert post(stranger[1],path,payload).status_code==404
    response=post(data['panel'][0][1],path,payload)
    assert response.status_code==201,response.content
    assert post(data['panel'][0][1],path,payload).status_code==201
    assert post(data['panel'][1][1],path,feedback(data)).status_code==409
    assert fetch_one('SELECT COUNT(*) AS n FROM feedback')['n']==1
    second=schedule(admin,data,round=2)
    assert second['round']==2
    assert data['panel'][1][1].get(BASE+path).status_code==200
    logs=json.dumps(fetch_all('SELECT new_value,old_value FROM audit_events'),default=str)
    assert 'Synthetic private feedback' not in logs
    assert 'Synthetic private feedback' not in json.dumps(fetch_all('SELECT result FROM recruitment_commands'),default=str)


@pytest.mark.parametrize('answers',[
    [],[{'question_id':str(uuid4()),'value':3}],
    'duplicate','boolean_rating','out_of_range',
])
def test_feedback_answer_validation(setup_interviews,admin,answers):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    if answers=='duplicate':
        answers=feedback(data)['answers']*2
    elif answers=='boolean_rating':
        answers=[{'question_id':data['question']['id'],'value':True}]
    elif answers=='out_of_range':
        answers=[{'question_id':data['question']['id'],'value':6}]
    assert send_feedback(data,interview,answers=answers).status_code==400
    assert fetch_one('SELECT COUNT(*) AS n FROM feedback')['n']==0


def test_confidential_feedback_later_panel_manager_grant_and_revoke(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview,confidential=True).status_code==201
    second_panel=make_panel(staff)
    schedule(admin,data,round=2,panel_ids=[str(second_panel[2])])
    path=BASE+f"interviews/{interview['id']}/feedback/"
    assert second_panel[1].get(path).status_code==404
    actor,client,manager_id=make_panel(staff,permissions=set())
    execute('UPDATE jobs SET hiring_manager_id=%s WHERE id=%s',(manager_id,data['job']['id']))
    assert client.get(path).status_code==404
    assert client.post(path+'access-request/').status_code==200
    assert client.get(path).status_code==404
    _,unauthorized=staff(role='admin',permissions={'interviews.schedule'})
    assert unauthorized.get(path).status_code==404
    assert unauthorized.put(path+'access/',{'manager_id':str(manager_id),'status':'granted'},content_type='application/json').status_code==403
    for status,expected in [('granted',200),('withdrawn',404)]:
        assert admin[1].put(path+'access/',{'manager_id':str(manager_id),'status':status},content_type='application/json').status_code==200
        assert client.get(path).status_code==expected
    assert data['panel'][1][1].get(path).status_code==200
    assert data['panel'][0][1].patch(path+'confidential/',{'confidential':False},content_type='application/json').status_code==200
    assert second_panel[1].get(path).status_code==200
    assert client.get(path).status_code==200


def test_hr_books_moves_and_cancels(setup_interviews,staff):
    data=setup_interviews
    hr=staff(role='hr')
    interview=schedule(hr,data)
    path=f"interviews/{interview['id']}/"
    start=timezone.now()+timedelta(days=5)
    moved=post(hr[1],path+'reschedule/',{'reason':'Panel is busy','expected_revision':1,'panel_ids':[str(data['panel'][0][2])],
        'starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()})
    assert moved.status_code==200,moved.content
    assert post(hr[1],path+'cancel/',{'reason':'Candidate unavailable','expected_revision':2}).status_code==200
    assert step(data['application'])=='schedule_pending'


def test_skip_requires_super_admin_no_self_approval_and_allows_next_round(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    path=f"interviews/{interview['id']}/skips/"
    response=post(data['panel'][0][1],path,{'reason':'Unavailable'})
    assert response.status_code==201,response.content
    skip_id=response.json()['id']
    _,hr=staff(role='hr')
    decision=f'feedback-skips/{skip_id}/decision/'
    assert post(hr,decision,{'approve':True,'reason':'Cover absence'}).status_code==403
    assert post(data['panel'][0][1],path,{'reason':'Again'}).status_code==409
    response=post(admin[1],decision,{'approve':True,'reason':'Cover absence'})
    assert response.status_code==200,response.content
    assert response.json()['decision_reason']=='Cover absence'
    assert post(admin[1],decision,{'approve':True,'reason':'Again'}).status_code==409
    assert send_feedback(data,interview).status_code==409
    # The interview itself still has to happen before HR decides.
    assert step(data['application'])=='scheduled'
    finish(interview)
    assert confirm(data,interview).status_code==200
    assert step(data['application'])=='feedback_submitted'
    assert schedule(admin,data,round=2)['round']==2


def test_super_admin_cannot_decide_own_panel_skip(setup_interviews,admin,staff):
    data=setup_interviews
    super_panel=make_panel(staff,role='super_admin',permissions={'interviews.take','interviews.schedule'})
    interview=schedule(admin,data,panel_ids=[str(super_panel[2]),str(data['panel'][0][2])])
    request=post(super_panel[1],f"interviews/{interview['id']}/skips/",{'reason':'Absent'})
    assert request.status_code==201
    assert post(super_panel[1],f"feedback-skips/{request.json()['id']}/decision/",{'approve':True,'reason':'Self'}).status_code==403
    assert post(super_panel[1],f"interviews/{interview['id']}/excuse/",{'reason':'Self'}).status_code==403
    assert post(admin[1],f"interviews/{interview['id']}/excuse/",{'reason':'Approved absence'}).status_code==200
    finish(interview)
    assert post(super_panel[1],f"interviews/{interview['id']}/confirm/",{'took_place':True}).status_code==200
    assert schedule(admin,data,round=2)['round']==2


def test_super_admin_only_panel_is_optional_and_no_automatic_skip(setup_interviews,admin,staff):
    data=setup_interviews
    super_panel=make_panel(staff,role='super_admin')
    interview=schedule(admin,data,panel_ids=[str(super_panel[2])])
    assert not interview['feedback_required']
    finish(interview)
    assert post(super_panel[1],f"interviews/{interview['id']}/confirm/",{'took_place':True}).status_code==200
    assert step(data['application'])=='feedback_submitted'
    assert post(super_panel[1],f"interviews/{interview['id']}/feedback/",feedback(data)).status_code==201  # Still welcome.
    assert schedule(admin,data,round=2)['round']==2
    assert fetch_one('SELECT COUNT(*) AS n FROM feedback_skips')['n']==0


def test_additional_answers_are_separate_immutable_and_panel_only(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview).status_code==201
    _,hr=staff(role='hr')
    path=f"interviews/{interview['id']}/feedback/"
    question={'id':str(uuid4()),'label':'Would you recommend?','kind':'yes_no'}
    request=post(hr,path+'questions/',{'question':question})
    assert request.status_code==201,request.content
    extra_id=request.json()['id']
    _,ordinary_admin=staff(role='admin',permissions={'interviews.schedule'})
    assert post(ordinary_admin,path+'questions/',{'question':{**question,'id':str(uuid4())}}).status_code==403
    assert post(hr,path+'questions/',{'question':question}).status_code==409
    assert post(hr,f'feedback-questions/{extra_id}/answer/',{'value':True}).status_code==403
    assert post(data['panel'][0][1],f'feedback-questions/{extra_id}/answer/',{'value':'true'}).status_code==400
    payload={'request_id':str(uuid4()),'value':True}
    assert post(data['panel'][0][1],f'feedback-questions/{extra_id}/answer/',payload).status_code==200
    assert post(data['panel'][0][1],f'feedback-questions/{extra_id}/answer/',payload).status_code==200
    assert post(data['panel'][1][1],f'feedback-questions/{extra_id}/answer/',{'value':False}).status_code==409
    saved=hr.get(BASE+path).json()
    assert saved['answers']==feedback(data)['answers']
    assert saved['additional_answers'][0]['answer'] is True
    assert saved['additional_answers'][0]['answered_by']==str(data['panel'][0][2])


def test_form_editor_can_edit_questions_but_not_workflow(setup_interviews,admin,staff):
    data=setup_interviews
    _,hr=staff(role='hr')
    assert hr.put(BASE+'settings/interviews/',data['config'],content_type='application/json').status_code==403
    question={'id':str(uuid4()),'kind':'written','label':'Explain your approach'}
    response=hr.put(BASE+'interview-rounds/1/questions/',{'questions':[question]},content_type='application/json')
    assert response.status_code==200,response.content
    assert schedule(admin,data)['form_snapshot']==[question]
    assert hr.put(BASE+'interview-rounds/1/questions/',{'questions':[question,question]},content_type='application/json').status_code==400


def test_daily_working_day_digest_dedup_both_panel_members_and_stop(setup_interviews,admin,monkeypatch):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    execute("UPDATE interviews SET starts_at='2026-12-25T05:00Z',ends_at='2026-12-25T06:00Z' WHERE id=%s",(interview['id'],))
    # Monday, 11:00 Kolkata, after configured reminder time.
    real_now=timezone.now
    monday=datetime(2026,12,28,5,30,tzinfo=dt_timezone.utc)
    monkeypatch.setattr(service.timezone,'now',lambda:monday)
    assert service.remind_missing()==2
    assert service.remind_missing()==0
    queued=fetch_all("SELECT * FROM email_outbox WHERE dedupe_key LIKE 'feedback.digest:%%'")
    assert len(queued)==2
    assert all('Synthetic private feedback' not in row['body'] for row in queued)
    execute("INSERT INTO holidays(day,name) VALUES ('2026-12-29','Test holiday')")
    monkeypatch.setattr(service.timezone,'now',lambda:monday+timedelta(days=1))
    assert service.remind_missing()==0
    monkeypatch.setattr(service.timezone,'now',lambda:monday+timedelta(days=5))
    assert service.remind_missing()==0
    monkeypatch.setattr(service.timezone,'now',lambda:monday+timedelta(days=2,hours=-4))
    assert service.remind_missing()==0
    monkeypatch.setattr(service.timezone,'now',lambda:monday+timedelta(days=2))
    assert service.remind_missing()==2
    monkeypatch.setattr(service.timezone,'now',real_now)
    assert send_feedback(data,interview).status_code==201
    monkeypatch.setattr(service.timezone,'now',lambda:monday+timedelta(days=3))
    assert service.remind_missing()==0


def test_permissions_csrf_and_stale_actor(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    _,stranger=staff(role='employee',permissions=set())
    assert stranger.get(BASE+f"interviews/{interview['id']}/").status_code==404
    assert stranger.get(BASE+'settings/interviews/').status_code==403
    assert post(stranger,f"applications/{data['application']['id']}/interviews/",booking(data)).status_code==403
    assert stranger.get(BASE+f"applications/{data['application']['id']}/interviews/").status_code==403
    actor,csrf_client=staff(csrf=True)
    assert post(csrf_client,f"applications/{data['application']['id']}/interviews/",booking(data)).status_code==403
    execute('DELETE FROM user_permissions WHERE user_id=%s',(admin[0].id,))
    from apps.recruitment.api.interview_schemas import Schedule
    from ninja.errors import HttpError
    with pytest.raises(HttpError) as exc:
        service.schedule(admin[0],data['application']['id'],Schedule(request_id=uuid4(),**booking(data)))
    assert exc.value.status_code==403


def test_a_round_can_be_booked_without_feedback(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data,feedback_needed=False)
    assert interview['feedback_required'] is False
    finish(interview)
    assert q_reminders()==[]
    assert confirm(data,interview).status_code==200
    # HR decides next. Nobody waits for the form.
    assert fetch_one('SELECT step FROM applications WHERE id=%s',(data['application']['id'],))['step']=='feedback_submitted'
    following=schedule(admin,data,round=2)
    assert following['feedback_required'] is True


def test_feedback_can_be_switched_while_the_interview_is_still_to_come(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data,feedback_needed=False)
    def move(**values):
        nonlocal interview
        response=post(admin[1],f"interviews/{interview['id']}/reschedule/",{**{k:v for k,v in booking(data).items() if k not in ('round','panel_ids')},
            'reason':'x','expected_revision':interview['revision'],**values})
        assert response.status_code==200,response.content
        interview=response.json()
        return interview['feedback_required']
    assert move() is False  # Another time changes nothing about it.
    assert move(panel_ids=[str(data['panel'][1][2])]) is False
    assert move(feedback_needed=True) is True
    assert move(feedback_needed=False) is False


def q_reminders():
    from apps.recruitment.queries import interviews
    return interviews.reminder_rows()


def test_an_interviewer_who_is_not_sure(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview,result='maybe').status_code==422
    assert send_feedback(data,interview,result='clarified').status_code==201
    assert admin[1].get(BASE+f"interviews/{interview['id']}/feedback/").json()['result']=='clarified'
    # Like after every verdict, HR decides next.
    assert fetch_one('SELECT step FROM applications WHERE id=%s',(data['application']['id'],))['step']=='feedback_submitted'


def job_form(client,job,position=1,questions=None):
    path=f"{BASE}jobs/{job['id']}/feedback-forms/{position}/"
    if questions is None:
        return client.delete(path)
    return client.put(path,{'questions':questions},content_type='application/json')


def test_job_has_its_own_form_and_goes_back_to_the_standard_one(setup_interviews,staff,make_job,admin):
    data=setup_interviews
    hr=staff(role='hr')[1]
    own={'id':str(uuid4()),'label':'Knows policy work','kind':'yes_no'}
    response=job_form(hr,data['job'],1,[own])
    assert response.status_code==200,response.content
    assert [(r['position'],r['own'],r['questions']) for r in response.json()]==[(1,True,[own]),(2,False,[])]
    # Nobody else's form changes.
    other=make_job()
    assert hr.get(BASE+f"jobs/{other['id']}/feedback-forms/").json()[0]['questions']==[data['question']]
    assert hr.get(BASE+'settings/interviews/').json()['rounds'][0]['questions']==[data['question']]
    interview=schedule(admin,data)
    assert interview['form_snapshot']==[own]
    # The booked interview keeps its questions.
    response=job_form(hr,data['job'])
    assert response.json()[0]=={'position':1,'name':'Technical','own':False,'questions':[data['question']]}
    assert admin[1].get(BASE+f"interviews/{interview['id']}/").json()['form_snapshot']==[own]
    actions=[r['action'] for r in fetch_all("SELECT action FROM audit_events WHERE action='jobs.feedback_form_updated'")]
    assert len(actions)==2


def test_job_form_access_and_validation(setup_interviews,staff):
    data=setup_interviews
    interviewer=data['panel'][0][1]
    assert interviewer.get(BASE+f"jobs/{data['job']['id']}/feedback-forms/").status_code==403
    assert job_form(interviewer,data['job'],1,[]).status_code==403
    assert job_form(interviewer,data['job']).status_code==403
    hr=staff(role='hr')[1]
    assert job_form(hr,data['job'],3,[]).status_code==404
    assert job_form(hr,{'id':uuid4()},1,[]).status_code==404
    assert job_form(hr,data['job'],1,[data['question']]*2).status_code==400


def test_new_version_starts_with_the_forms_of_the_job(setup_interviews,admin):
    data=setup_interviews
    own={'id':str(uuid4()),'label':'Portfolio','kind':'rating'}
    assert job_form(admin[1],data['job'],2,[own]).status_code==200
    job=admin[1].get(BASE+f"jobs/{data['job']['id']}/").json()
    values={key:job[key] for key in ('title','department_id','location','description','hiring_manager_id')}
    response=admin[1].post(BASE+f"jobs/{job['id']}/versions/",{**values,'slug':'again-'+uuid4().hex[:8],'status':'draft'},content_type='application/json')
    assert response.status_code==201,response.content
    rounds=admin[1].get(BASE+f"jobs/{response.json()['id']}/feedback-forms/").json()
    assert [r['own'] for r in rounds]==[False,True] and rounds[1]['questions']==[own]


def test_extra_question_joins_the_form_of_the_job_only(setup_interviews,admin):
    data=setup_interviews
    assert job_form(admin[1],data['job'],1,[data['question']]).status_code==200
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview).status_code==201
    extra={'id':str(uuid4()),'label':'One more','kind':'written'}
    assert post(admin[1],f"interviews/{interview['id']}/feedback/questions/",{'question':extra}).status_code==201
    assert admin[1].get(BASE+f"jobs/{data['job']['id']}/feedback-forms/").json()[0]['questions']==[data['question'],extra]
    assert admin[1].get(BASE+'settings/interviews/').json()['rounds'][0]['questions']==[data['question']]


def facts_one_by_one(client,application_id,actor):
    """What the website found out with separate requests for every interview."""
    shown = {}
    for interview in client.get(BASE+f'applications/{application_id}/interviews/').json():
        if interview['status']!='scheduled':
            continue
        path = BASE+f"interviews/{interview['id']}/"
        answer = client.get(path+'feedback/')
        access = client.get(path+'feedback/access/')
        skips = client.get(path+'skips/').json()
        shown[interview['id']] = {
            **{key:interview[key] for key in ('round','starts_at','ends_at','provider','meeting_link','revision','integration_status',
                                              'panel_ids','took_place','feedback_required','feedback_complete')},
            'application_id':str(application_id),
            'result':answer.json()['result'] if answer.status_code==200 else None,
            'confidential':answer.json()['confidential'] if answer.status_code==200 else None,
            'skip':{key:skips[-1][key] for key in ('id','status','reason')} if skips else None,
            'access':[{key:row[key] for key in ('manager_id','status')} for row in access.json()]
                     if access.status_code==200 and answer.json().get('confidential') else []}
    return shown


@pytest.mark.parametrize('confidential',[False,True])
def test_the_list_of_rounds_says_what_every_reader_may_see_one_by_one(setup_interviews,admin,staff,confidential):
    data=setup_interviews
    first=schedule(admin,data)
    finish(first)
    assert send_feedback(data,first,confidential=confidential).status_code==201
    later=make_panel(staff)
    second=schedule(admin,data,round=2,panel_ids=[str(later[2])])
    assert post(later[1],f"interviews/{second['id']}/skips/",{'reason':'Away that week'}).status_code==201
    managers=[make_panel(staff,permissions={'interviews.schedule'}) for _ in range(3)]
    hiring,reports_to,stranger=managers
    execute('UPDATE jobs SET hiring_manager_id=%s WHERE id=%s',(hiring[2],data['job']['id']))
    execute('UPDATE employees SET manager_id=%s WHERE id=%s',(reports_to[2],data['panel'][0][2]))
    feedback_path=BASE+f"interviews/{first['id']}/feedback/"
    for manager,status in ((hiring,'granted'),(reports_to,'declined')):
        assert admin[1].put(feedback_path+'access/',{'manager_id':str(manager[2]),'status':status},content_type='application/json').status_code==200
    # A grant says nothing once they no longer manage anybody here.
    feedback_id=fetch_one('SELECT id FROM feedback')['id']
    execute("INSERT INTO feedback_access(feedback_id,manager_id,status,decided_by,decided_at) VALUES (%s,%s,'granted',%s,now())",
            (feedback_id,stranger[2],admin[0].id))
    readers={'super admin':admin,'admin':staff(role='admin'),'hr':staff(role='hr'),'hiring manager':hiring,'reporting manager':reports_to,
             'former manager':stranger,'first panel':data['panel'][0],'later panel':later,
             'hr without confidential':staff(role='hr',permissions={'candidates.manage'})}
    seen={}
    for name,(actor,client,*_) in readers.items():
        response=client.get(BASE+'interviews/')
        assert response.status_code==200,(name,response.content)
        rows={row['id']:row for row in response.json()['items']}
        forms={key:row.pop('form_snapshot') for key,row in rows.items()}
        for row in rows.values():
            row.pop('id')
        assert rows==facts_one_by_one(client,data['application']['id'],actor),name
        seen[name]=rows[first['id']]['result'] if first['id'] in rows else 'not listed'
        # Only the interviewer who still has to answer gets a form.
        assert [key for key,form in forms.items() if form]==[],name
        assert 'Synthetic private feedback' not in response.content.decode()
    hidden=None if confidential else 'cleared'
    assert seen=={'super admin':'cleared','admin':'cleared','hr':'cleared','hiring manager':'cleared','reporting manager':hidden,
                  'former manager':hidden,'first panel':'cleared','later panel':'not listed','hr without confidential':hidden}
    _,outsider=staff(role='employee',permissions={'reviews.do'})
    assert outsider.get(BASE+'interviews/').status_code==403


def test_the_list_of_rounds_has_the_form_of_who_must_fill_it_in(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data)
    def form(client):
        return client.get(BASE+'interviews/').json()['items'][0]['form_snapshot']
    assert form(data['panel'][0][1])==[data['question']] and form(admin[1])==[]
    finish(interview)
    assert send_feedback(data,interview).status_code==201
    assert form(data['panel'][0][1])==[]


def test_the_list_of_rounds_takes_as_many_queries_for_many_people(setup_interviews,admin,submit,django_assert_num_queries):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    data=setup_interviews
    schedule(admin,data)
    with CaptureQueriesContext(connection) as one:
        assert admin[1].get(BASE+'interviews/').json()['total']==1
        queries=len(one)  # Every request starts the count again.
    for number in range(2,5):
        _,application=submit(email=f'person{number}@example.com')
        to_schedule(application)
        schedule(admin,{**data,'application':application},starts_at=(timezone.now()+timedelta(days=number*3)).isoformat(),
                 ends_at=(timezone.now()+timedelta(days=number*3,hours=1)).isoformat())
    with django_assert_num_queries(queries):
        page=admin[1].get(BASE+'interviews/',{'limit':3}).json()
    assert page['total']==4 and len(page['items'])==3
    # People who are past the interviews are left out.
    execute("UPDATE applications SET step='call_pending' WHERE id=%s",(data['application']['id'],))
    assert admin[1].get(BASE+'interviews/').json()['total']==3
