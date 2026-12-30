from datetime import datetime, timedelta, timezone as dt_timezone
import json
from pathlib import Path
from uuid import uuid4
import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from ninja.errors import HttpError
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.api.interview_schemas import Schedule
from apps.recruitment.services import interviews as service
from .test_interviews import (BASE, setup_interviews, booking, schedule, finish, feedback, send_feedback, post, make_panel, to_schedule, step, confirm)

pytestmark=pytest.mark.django_db


def test_conflicting_interviewer_times_across_applications(setup_interviews,admin,submit):
    data=setup_interviews
    interview=schedule(admin,data)
    _,other=submit(data['job'],email='another@example.test')
    to_schedule(other)
    path=f"applications/{other['id']}/interviews/"
    response=post(admin[1],path,booking(data,starts_at=interview['starts_at'],ends_at=interview['ends_at']))
    assert response.status_code==409
    response=post(admin[1],path,booking(data,starts_at=interview['ends_at'],ends_at=(timezone.now()+timedelta(days=2,hours=2)).isoformat()))
    assert response.status_code==201,response.content


def test_scheduling_rolls_back_interview_stage_history_and_notifications(setup_interviews,admin,monkeypatch):
    data=setup_interviews
    def fail(*args,**kwargs):
        raise RuntimeError('Synthetic audit outage')
    monkeypatch.setattr(service,'audit',fail)
    with pytest.raises(RuntimeError,match='Synthetic audit outage'):
        service.schedule(admin[0],data['application']['id'],Schedule(request_id=uuid4(),**booking(data)))
    assert fetch_one('SELECT COUNT(*) AS n FROM interviews')['n']==0
    assert fetch_one('SELECT COUNT(*) AS n FROM interview_changes')['n']==0
    assert step(data['application'])=='schedule_pending'
    assert fetch_one('SELECT COUNT(*) AS n FROM recruitment_commands')['n']==0


@pytest.mark.parametrize('value,kind,expected',[(True,'yes_no',201),(False,'yes_no',201),('Clarified, yes','yes_no',201),('Detailed explanation','written',201),
    (1,'yes_no',400),('Yes','yes_no',400),('Clarified, yes','rating',400),('Clarified, yes','agreement',400),(False,'written',400),('', 'written',422)])
def test_question_types_and_notes(setup_interviews,admin,value,kind,expected):
    data=setup_interviews
    data['question']['kind']=kind
    data['config']['rounds'][0]['questions']=[data['question']]
    admin[1].put(BASE+'settings/interviews/',data['config'],content_type='application/json')
    interview=schedule(admin,data)
    finish(interview)
    response=send_feedback(data,interview,answers=[{'question_id':data['question']['id'],'value':value}])
    assert response.status_code==expected,response.content
    if expected==201:
        saved=fetch_one('SELECT answers FROM feedback WHERE interview_id=%s',(interview['id'],))['answers']
        saved=json.loads(saved) if isinstance(saved,str) else saved
        assert saved==[{'question_id':data['question']['id'],'value':value}]


def test_workflow_config_bounds_and_strict_settings_policy(setup_interviews,admin,staff):
    data=setup_interviews
    config=data['config']
    for invalid in ({**config,'rounds':[]},{**config,'rounds':config['rounds']*4},
                    {**config,'reminder_time':'09:00:01'},
                    {**config,'rounds':[{'name':'Duplicate','questions':[data['question']]*2}]}):
        assert admin[1].put(BASE+'settings/interviews/',invalid,content_type='application/json').status_code==422
    execute('UPDATE settings SET skip_needs_approval=false')
    interview=schedule(admin,data)
    result=post(data['panel'][0][1],f"interviews/{interview['id']}/skips/",{'reason':'Need a skip'})
    assert result.status_code==201
    assert fetch_one('SELECT status,decided_by FROM feedback_skips')=={'status':'pending','decided_by':None}
    assert admin[1].get(BASE+'feedback-skips/pending/').status_code==200
    assert len(admin[1].get(BASE+'feedback-skips/pending/').json())==1
    assert data['panel'][0][1].get(BASE+'feedback-skips/pending/').status_code==403
    decision=f"feedback-skips/{result.json()['id']}/decision/"
    payload={'request_id':str(uuid4()),'approve':False,'reason':'Please submit form'}
    assert post(admin[1],decision,payload).status_code==200
    assert post(admin[1],decision,payload).status_code==200
    assert admin[1].get(BASE+'feedback-skips/pending/').json()==[]
    assert post(data['panel'][1][1],f"interviews/{interview['id']}/skips/",{'reason':'Another request'}).status_code==201
    finish(interview)
    assert send_feedback(data,interview).status_code==201
    assert admin[1].get(BASE+'feedback-skips/pending/').json()==[]


def test_history_lists_own_panels_only_and_form_read_access(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    path=f"applications/{data['application']['id']}/interviews/"
    assert len(data['panel'][0][1].get(BASE+path).json())==1
    stranger=make_panel(staff)
    assert stranger[1].get(BASE+path).json()==[]
    assert data['panel'][0][1].get(BASE+f"interviews/{interview['id']}/skips/").status_code==200
    assert stranger[1].get(BASE+f"interviews/{interview['id']}/skips/").status_code==404
    assert admin[1].get(BASE+'settings/interviews/').status_code==200
    assert data['panel'][0][1].get(BASE+'settings/interviews/').status_code==200


def test_reschedule_rejects_completed_round_and_earlier_overlap(setup_interviews,admin):
    data=setup_interviews
    first=schedule(admin,data)
    finish(first)
    first=admin[1].get(BASE+f"interviews/{first['id']}/").json()
    assert post(admin[1],f"interviews/{first['id']}/excuse/",{'reason':'Approved'}).status_code==200
    assert confirm(data,first).status_code==200
    second=schedule(admin,data,round=2)
    payload={'starts_at':first['starts_at'],'ends_at':first['ends_at'],'reason':'Earlier','expected_revision':1}
    assert post(admin[1],f"interviews/{second['id']}/reschedule/",payload).status_code in (400,409)
    assert post(admin[1],f"interviews/{first['id']}/cancel/",{'reason':'Cancel','expected_revision':1}).status_code==409


def test_access_only_relevant_manager_and_no_feedback_disclosure(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview,confidential=True).status_code==201
    unrelated=make_panel(staff,permissions=set())
    path=BASE+f"interviews/{interview['id']}/feedback/"
    assert unrelated[1].post(path+'access-request/').status_code==404
    assert admin[1].put(path+'access/',{'manager_id':str(unrelated[2]),'status':'granted'},content_type='application/json').status_code==404
    execute('UPDATE employees SET manager_id=%s WHERE id=%s',(unrelated[2],data['panel'][0][2]))
    assert unrelated[1].post(path+'access-request/').status_code==200
    assert unrelated[1].post(path+'access-request/').status_code==200
    response=admin[1].get(path+'access/')
    assert response.status_code==200 and len(response.json())==1
    assert unrelated[1].get(path+'access/').status_code==403
    assert unrelated[1].patch(path+'confidential/',{'confidential':False},content_type='application/json').status_code==403


def test_additional_questions_update_future_forms_not_saved_feedback(setup_interviews,admin,staff):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    assert send_feedback(data,interview).status_code==201
    _,hr=staff(role='hr')
    question={'id':str(uuid4()),'kind':'written','label':'Additional explanation'}
    path=f"interviews/{interview['id']}/feedback/questions/"
    assert post(hr,path,{'question':question}).status_code==201
    config=admin[1].get(BASE+'settings/interviews/').json()
    assert config['rounds'][0]['questions']==[data['question'],question]
    saved=admin[1].get(BASE+f"interviews/{interview['id']}/feedback/").json()
    assert saved['questions']==[data['question']] and saved['answers']==feedback(data)['answers']
    assert post(hr,path,{'question':data['question']}).status_code==409


def test_feedback_reminder_command_and_migration_reverse_guard(setup_interviews,admin):
    from django.core.management import call_command
    import io
    data=setup_interviews
    interview=schedule(admin,data)
    output=io.StringIO()
    call_command('remind_missing_feedback',stdout=output)
    assert 'feedback digests' in output.getvalue()
    reverse=Path(__file__).resolve().parents[2]/'common'/'db'/'schema'/'0006_interviews_down.sql'
    with pytest.raises(DatabaseError,match='Cannot discard interview'):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(reverse.read_text(encoding='utf-8'))
    assert admin[1].get(BASE+f"interviews/{interview['id']}/").status_code==200


def test_in_person_provider_and_current_departure_denies_assignment(setup_interviews,admin):
    data=setup_interviews
    execute("UPDATE employees SET meeting_provider='in_person' WHERE id=%s",(data['panel'][0][2],))
    assert schedule(admin,data)['provider']=='in_person'
    execute("UPDATE interviews SET status='cancelled'")
    to_schedule(data['application'])
    execute('UPDATE employees SET left_on=CURRENT_DATE WHERE id=%s',(data['panel'][0][2],))
    assert post(admin[1],f"applications/{data['application']['id']}/interviews/",booking(data)).status_code==404


@pytest.mark.parametrize('mode',['excused','withdrawn'])
def test_no_feedback_digest_after_excusal_or_hold(setup_interviews,admin,monkeypatch,mode):
    data=setup_interviews
    interview=schedule(admin,data)
    finish(interview)
    if mode=='excused':
        assert post(admin[1],f"interviews/{interview['id']}/excuse/",{'reason':'No feedback needed'}).status_code==200
    else:
        execute("UPDATE applications SET step='withdrawn',left_step='scheduled'")
    monkeypatch.setattr(service.timezone,'now',lambda:datetime(2026,12,28,5,30,tzinfo=dt_timezone.utc))
    assert service.remind_missing()==0
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE 'feedback.digest:%%'")['n']==0


def test_excused_feedback_does_not_prevent_moving_or_cancelling_appointment(setup_interviews,admin):
    data=setup_interviews
    interview=schedule(admin,data)
    assert post(admin[1],f"interviews/{interview['id']}/excuse/",{'reason':'Feedback excused'}).status_code==200
    values=booking(data)
    payload={'starts_at':values['starts_at'],'ends_at':values['ends_at'],'reason':'Candidate requested a later time','expected_revision':1}
    response=post(admin[1],f"interviews/{interview['id']}/reschedule/",payload)
    assert response.status_code==200,response.content
    assert response.json()['feedback_complete']
    assert post(admin[1],f"interviews/{interview['id']}/cancel/",{'reason':'Candidate unavailable','expected_revision':2}).status_code==200
