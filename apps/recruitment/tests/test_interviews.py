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


@pytest.fixture
def setup_interviews(admin,staff,submit):
    people = [make_panel(staff),make_panel(staff)]
    question = {'id':str(uuid4()),'label':'Technical ability','kind':'rating'}
    config = {'rounds':[{'name':'Technical','questions':[question]},{'name':'Culture','questions':[]}],'reminder_time':'09:00'}
    response = admin[1].put(BASE+'settings/interviews/',config,content_type='application/json')
    assert response.status_code==200,response.content
    job,application = submit()
    execute("UPDATE applications SET stage='screened' WHERE id=%s",(application['id'],))
    return {'panel':people,'question':question,'job':job,'application':application,'config':config}


def booking(data,**values):
    start = timezone.now()+timedelta(days=1+values.get('round',1))
    return {'round':1,'panel_ids':[str(p[2]) for p in data['panel']],
            'starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat(),**values}


def schedule(admin,data,**values):
    response = post(admin[1],f"applications/{data['application']['id']}/interviews/",booking(data,**values))
    assert response.status_code==201,response.content
    return response.json()


def finish(interview):
    execute("UPDATE interviews SET starts_at=now()-interval '2 hours',ends_at=now()-interval '1 hour' WHERE id=%s",(interview['id'],))


def feedback(data,**values):
    return {'answers':[{'question_id':data['question']['id'],'value':4}], 'note':'Synthetic private feedback', 'result':'cleared',**values}


def send_feedback(data,interview,**values):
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
    assert fetch_one('SELECT stage FROM applications')['stage']=='interviewing'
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
    assert schedule(admin,data,round=2)['round']==2


def test_super_admin_only_panel_is_optional_and_no_automatic_skip(setup_interviews,admin,staff):
    data=setup_interviews
    super_panel=make_panel(staff,role='super_admin')
    interview=schedule(admin,data,panel_ids=[str(super_panel[2])])
    assert not interview['feedback_required']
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


def test_hiring_gate_rejected_feedback_hold_and_no_auto_rejection_email(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data)
    path=f"applications/{data['application']['id']}/hiring-decision/"
    assert post(admin[1],path,{'stage':'offer','reason':'Ready'}).status_code==409
    finish(interview)
    assert send_feedback(data,interview,result='rejected').status_code==201
    # A submitted negative result is retained for HR's decision; it is not an automatic rejection.
    assert post(admin[1],f"applications/{data['application']['id']}/interviews/",booking(data,round=2)).status_code==201
    assert post(admin[1],path,{'stage':'on_hold','reason':'Reconsider'}).status_code==200
    assert post(admin[1],path,{'stage':'interviewing','reason':'Resume'}).status_code==200
    assert post(admin[1],path,{'stage':'rejected','reason':'Not selected'}).status_code==200
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE 'rejection:%%'")['n']==0


def test_offer_then_hired_after_completed_configured_rounds(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview).status_code==201
    second=schedule(admin,data,round=2)
    finish(second)
    assert send_feedback(data,second,answers=[]).status_code==201
    path=f"applications/{data['application']['id']}/hiring-decision/"
    assert post(admin[1],path,{'stage':'hired','reason':'Skip offer'}).status_code==409
    assert post(admin[1],path,{'stage':'offer','reason':'Offer approved'}).status_code==200
    assert post(admin[1],path,{'stage':'hired','reason':'Offer accepted'}).status_code==200


def test_daily_working_day_digest_dedup_both_panel_members_and_stop(setup_interviews,admin,monkeypatch):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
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
