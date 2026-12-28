from datetime import timedelta
from uuid import uuid4
import json
import pytest
from django.utils import timezone
from apps.common.db.queries import execute, fetch_all, fetch_one
from .test_reviews import post, patch, reviewers
from apps.recruitment.api.workflow_schemas import CallInput
from apps.recruitment.services.screening import log_call
from ninja.errors import HttpError

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


@pytest.fixture
def shortlisted(reviewers, submit):
    _, application = submit()
    review = fetch_one('SELECT id FROM reviews')
    response = post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision':'shortlist'})
    assert response.status_code == 200
    return application


@pytest.fixture
def hr(staff):
    return staff(role='hr')


def test_call_details_and_pay_are_private(shortlisted, hr, staff, admin, reviewers):
    application_id = shortlisted['id']
    path = f'applications/{application_id}/calls/'
    body = {'request_id':str(uuid4()), 'outcome':'connected','recommendation':'proceed','current_pay':500000,
        'expected_pay':700000,'experience_years':'3.5','notice_period_days':30,'can_join_from':'2027-02-01',
        'city':'Synthetic City','work_mode':'hybrid','other_offers':'private offer','reason_for_moving':'private reason','notes':'private notes'}
    assert post(admin[1], path, body).status_code == 403
    # Even explicitly granting calls.log does not allow a non-HR account to log calls.
    actor, non_hr = staff(role='admin', permissions={'calls.log','pay.view','candidates.manage'})
    assert post(non_hr, path, body).status_code == 403
    response = post(hr[1], path, body)
    assert response.status_code == 200, response.content
    assert response.json()['current_pay'] == 500000
    assert response.json()['called_by'] == str(hr[0].id)
    assert response.json()['can_join_from'] == '2027-02-01'
    assert post(hr[1], path, body).json()['id'] == response.json()['id']
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 1
    assert fetch_one('SELECT stage FROM applications')['stage'] == 'screened'
    assert admin[1].get(BASE + path).status_code == 200
    assert reviewers[0][1].get(BASE + path).status_code == 403
    _, no_pay = staff(role='admin')
    assert no_pay.get(BASE + path).status_code == 403
    public_fields = admin[1].get(BASE + f'applications/{application_id}/').content.decode()
    assert '500000' not in public_fields and 'private notes' not in public_fields
    audit = json.dumps(fetch_all('SELECT new_value FROM audit_events'))
    assert '500000' not in audit and 'private notes' not in audit and 'private reason' not in audit


@pytest.mark.parametrize('body,code', [({'outcome':'call_back'},400),
    ({'outcome':'call_back','callback_at':'2020-01-01T10:00:00Z'},400),
    ({'outcome':'call_back','callback_at':'2027-01-01T10:00:00'},422),
    ({'outcome':'no_answer','callback_at':'2030-01-01T00:00:00Z'},400),
    ({'outcome':'connected'},400), ({'outcome':'no_answer','recommendation':'hold'},400),
    ({'outcome':'connected','recommendation':'proceed','current_pay':-1},422),
    ({'outcome':'no_answer','called_by':str(uuid4())},422),
    ({'outcome':'connected','recommendation':'proceed','can_join_from':'2027-02-31'},422)])
def test_call_validation_rolls_back(shortlisted, hr, body, code):
    response = post(hr[1], f"applications/{shortlisted['id']}/calls/", body)
    assert response.status_code == code, response.content
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 0


def test_null_character_is_rejected_in_call_notes(shortlisted,hr):
    assert post(hr[1],f"applications/{shortlisted['id']}/calls/",{'outcome':'no_answer','notes':'bad\x00text'}).status_code == 422


@pytest.mark.parametrize('change', ['role', 'power', 'inactive'])
def test_stale_authenticated_actor_cannot_log_after_revocation(shortlisted,hr,change):
    actor = hr[0]
    if change == 'role':
        execute("UPDATE users SET role='admin' WHERE id=%s",(actor.id,))
    elif change == 'power':
        execute("DELETE FROM user_permissions WHERE user_id=%s AND permission_id=(SELECT id FROM permissions WHERE key='calls.log')",(actor.id,))
    else:
        execute('UPDATE users SET is_active=false WHERE id=%s',(actor.id,))
    with pytest.raises(HttpError) as error:
        log_call(actor,shortlisted['id'],CallInput(request_id=uuid4(),outcome='no_answer'))
    assert error.value.status_code == 403
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 0


@pytest.mark.parametrize('body,stage', [({'outcome':'connected','recommendation':'hold'},'on_hold'),
    ({'outcome':'connected','recommendation':'reject'},'rejected'), ({'outcome':'not_interested'},'withdrawn'),
    ({'outcome':'no_answer'},'shortlisted')])
def test_screening_outcomes(shortlisted, hr, body, stage):
    assert post(hr[1], f"applications/{shortlisted['id']}/calls/", body).status_code == 200
    assert fetch_one('SELECT stage FROM applications')['stage'] == stage
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE 'rejection:%%'")['n'] == 0


def test_callback_queue_is_scoped_and_latest_call_supersedes(shortlisted, hr, staff):
    future = (timezone.now() + timedelta(days=1)).isoformat()
    application_id = shortlisted['id']
    path = f'applications/{application_id}/calls/'
    assert post(hr[1], path, {'outcome':'call_back','callback_at':future}).status_code == 200
    query = {'through':(timezone.now()+timedelta(days=2)).isoformat()}
    assert hr[1].get(BASE + 'screening-callbacks/', query).json()['total'] == 1
    _, outsider = staff(role='employee', permissions={'pay.view'})
    assert outsider.get(BASE + path).status_code == 404
    assert outsider.get(BASE + 'screening-callbacks/', query).json()['total'] == 0
    assert post(hr[1], path, {'outcome':'no_answer'}).status_code == 200
    assert hr[1].get(BASE + 'screening-callbacks/', query).json()['total'] == 0


def test_disabled_screening_and_stage_conflicts(shortlisted, hr, admin):
    patch(admin[1], 'settings/recruitment/', {'screening_call':False})
    assert post(hr[1], f"applications/{shortlisted['id']}/calls/", {'outcome':'no_answer'}).status_code == 409


def test_manual_stage_rules_and_withdrawn_reviews(reviewers, submit, admin):
    _, application = submit()
    path = f"applications/{application['id']}/stage/"
    payload = {'request_id':str(uuid4()),'stage':'on_hold','reason':'Synthetic pause'}
    assert post(admin[1], path, payload).status_code == 200
    assert fetch_one('SELECT status FROM reviews')['status'] == 'withdrawn'
    assert post(admin[1], path, payload).status_code == 200
    assert post(admin[1], path, {'stage':'applied','reason':'Resume'}).status_code == 200
    assert fetch_one("SELECT COUNT(*) AS n FROM reviews WHERE status='pending'")['n'] == 1
    assert post(admin[1], path, {'stage':'applied','reason':'Bypass'}).status_code == 200
    # The newly pending review is withdrawn and immediately replaced through the configured main.
    assert post(admin[1], path, {'stage':'rejected','reason':'Synthetic decline'}).status_code == 200
    assert post(admin[1], path, {'stage':'applied','reason':'Bypass'}).status_code == 409
    assert post(admin[1], path, {'stage':'hired','reason':'Bypass'}).status_code == 422
    assert post(admin[1], path, {'stage':'on_hold','reason':'Reconsider'}).status_code == 200


def test_manual_changes_cannot_bypass_interview_or_hiring_workflows(shortlisted, admin):
    execute("UPDATE applications SET stage='interviewing' WHERE id=%s", (shortlisted['id'],))
    assert post(admin[1], f"applications/{shortlisted['id']}/stage/", {'stage':'rejected','reason':'Late change'}).status_code == 409
