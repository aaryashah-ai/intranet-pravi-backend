from datetime import timedelta
from uuid import uuid4
import json
import pytest
from django.utils import timezone
from apps.common.db.queries import execute, fetch_all, fetch_one
from .test_reviews import move, pending, post, reviewers, step  # noqa: F401
from apps.recruitment.api.workflow_schemas import CallInput
from apps.recruitment.services.screening import log_call
from ninja.errors import HttpError

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


@pytest.fixture
def shortlisted(reviewers, pending, admin):
    """Shortlisted by the manager, so waiting for a screening call."""
    _, application = pending
    review = fetch_one('SELECT id FROM reviews')
    response = post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision':'shortlist'})
    assert response.status_code == 200
    assert step(application) == 'screening_pending'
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
    assert step(shortlisted) == 'screened'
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
    ({'outcome':'connected'},400), ({'outcome':'no_answer','recommendation':'reject'},400), ({'outcome':'connected','recommendation':'hold'},422),
    ({'outcome':'connected','recommendation':'proceed','current_pay':-1},422),
    ({'outcome':'no_answer','called_by':str(uuid4())},422),
    ({'outcome':'connected','recommendation':'proceed','can_join_from':'2027-02-31'},422)])
def test_call_validation_rolls_back(shortlisted, hr, body, code):
    response = post(hr[1], f"applications/{shortlisted['id']}/calls/", body)
    assert response.status_code == code, response.content
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 0


def test_pay_can_be_split_into_fixed_and_variable(shortlisted, hr):
    path = f"applications/{shortlisted['id']}/calls/"
    call = {'outcome':'connected','recommendation':'proceed','current_pay':900000,'current_pay_variable':100000,'expected_pay':1200000}
    response = post(hr[1], path, call)
    assert response.status_code == 200, response.content
    saved = hr[1].get(BASE + path).json()['items'][0]
    assert saved == response.json()
    assert (saved['current_pay'], saved['current_pay_variable']) == (900000, 100000)
    assert (saved['expected_pay'], saved['expected_pay_variable']) == (1200000, None)  # The split is optional.


@pytest.mark.parametrize('pay', [{'current_pay':500000,'current_pay_variable':500001}, {'expected_pay_variable':1}])
def test_variable_pay_must_fit_in_the_total(shortlisted, hr, pay):
    body = {'outcome':'connected','recommendation':'proceed',**pay}
    assert post(hr[1], f"applications/{shortlisted['id']}/calls/", body).status_code == 400
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 0


def test_null_character_is_rejected_in_call_notes(shortlisted,hr):
    assert post(hr[1],f"applications/{shortlisted['id']}/calls/",{'outcome':'no_answer','notes':'bad\x00text'}).status_code == 422


@pytest.mark.parametrize('change', ['role', 'power', 'inactive'])
def test_stale_authenticated_actor_cannot_log_after_revocation(shortlisted,hr,change):
    actor = hr[0]
    if change == 'role':
        execute("UPDATE users SET role='admin' WHERE id=%s",(actor.id,))
    elif change == 'power':
        execute("DELETE FROM user_permissions WHERE user_id=%s AND permission_id IN (SELECT id FROM permissions WHERE key IN ('calls.log','calls.create'))",(actor.id,))
    else:
        execute('UPDATE users SET is_active=false WHERE id=%s',(actor.id,))
    with pytest.raises(HttpError) as error:
        log_call(actor,shortlisted['id'],CallInput(request_id=uuid4(),outcome='no_answer'))
    assert error.value.status_code == 403
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 0


@pytest.mark.parametrize('body,target', [({'outcome':'connected','recommendation':'proceed'},'screened'),
    ({'outcome':'connected','recommendation':'reject'},'rejected'), ({'outcome':'not_interested'},'withdrawn'),
    ({'outcome':'no_answer'},'screening_pending')])
def test_screening_outcomes(shortlisted, hr, body, target):
    assert post(hr[1], f"applications/{shortlisted['id']}/calls/", body).status_code == 200
    assert step(shortlisted) == target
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


def test_calls_belong_to_the_screening_step(shortlisted, hr):
    path = f"applications/{shortlisted['id']}/calls/"
    assert post(hr[1], path, {'outcome':'connected','recommendation':'proceed'}).status_code == 200
    assert post(hr[1], path, {'outcome':'no_answer'}).status_code == 409


def test_latest_calls_give_lists_the_same_pay_to_the_same_people(shortlisted, hr, staff, admin, reviewers):
    application_id = str(shortlisted['id'])
    path = f'applications/{application_id}/calls/'
    for pay, notice in ((500000, 60), (700000, 30)):
        # The step moves on after the first call, so the second is written the way a later call would be.
        execute("UPDATE applications SET step='screening_pending' WHERE id=%s", (application_id,))
        assert post(hr[1], path, {'request_id': str(uuid4()), 'outcome': 'connected', 'recommendation': 'proceed', 'current_pay': 400000,
                                  'expected_pay': pay, 'notice_period_days': notice, 'notes': 'private notes'}).status_code == 200
    latest = BASE + 'screening-calls/latest/'
    for _, client in (hr, admin):
        call = client.get(BASE + path, {'limit': 1}).json()['items'][0]
        answer = client.get(latest).json()
        assert answer['items'] == [{'application_id': application_id, 'expected_pay': 700000, 'notice_period_days': 30}]
        assert answer['total'] == 1 and call['expected_pay'] == 700000
    for _, client in (reviewers[0][:2], staff(role='admin')):
        assert client.get(latest).status_code == client.get(BASE + path).status_code == 403
    # Someone with pay.view still sees only the candidates who are theirs.
    _, other = staff(role='employee', permissions={'pay.view', 'reviews.do'})
    assert other.get(latest).json()['items'] == []
    execute("UPDATE applications SET step='rejected',left_step='screened' WHERE id=%s", (application_id,))
    assert hr[1].get(latest).json()['total'] == 0
