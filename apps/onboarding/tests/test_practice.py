"""Staging and local: every step can be tried. Nothing happens at Google and no email is sent."""
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from ninja.errors import HttpError

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.services.actors import current_actor
from apps.hrms.services.requests import submit_leave_request
from apps.onboarding.services import upkeep
from apps.onboarding.services.accounts import create_due
from apps.people.services.common import today
from .conftest import DETAILS, FORMS, HR, Joiner, Welcome, pdf, send, verify, welcome_page

pytestmark = pytest.mark.django_db


def count(table):
    return fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n']


@pytest.fixture
def joined(begin):
    """Started, and signed in as the new joiner."""
    def make(**values):
        joiner = begin(**values)[1]['joiner']
        return joiner, Joiner(joiner['id'])
    return make


# ---------- the whole way ----------
def test_from_the_accepted_offer_to_the_whole_intranet(hr, begin, offered):
    application = offered(step='accepted')
    setup = hr[1].get(f'{HR}setup/?application_id={application}').json()
    assert setup['candidate']['suggested_email'] == 'ananya.rao@example.test' and setup['candidate']['contact_email'] == 'ananya@mail.example'
    employees = count('employees')
    answer = begin(application=application)[1]
    started = answer['joiner']
    assert [row['title'] for row in answer['would']] == [
        'Google account would be created', 'Intranet login created, for the two forms only', 'Email would be sent']
    assert started['status'] == 'sent' and started['company_email'] == 'ananya.rao@example.test'
    joiner = Joiner(started['id'])
    me = joiner.client.get('/api/v1/me/').json()
    assert me['is_joining'] and me['permissions'] == []
    forms = joiner.forms()
    known = {row['fills']: row['value'] for row in forms['answers'] if row['fills']}
    assert known['name'] == 'Ananya Rao' and known['phone'] == '+91 90000 00000'
    assert {row['section'] for row in forms['answers']} == {'details', 'documents'}
    assert 'Last three salary slips' not in {row['label'] for row in forms['answers']}  # For experienced people only.
    assert joiner.submit().status_code == 400
    joiner.fill()
    assert joiner.submit().json() == {'status': 'to_verify'}
    waiting = joiner.forms()
    assert waiting['status'] == 'to_verify' and waiting['answers'] == [] and joiner.submit().status_code == 409
    assert send(hr[1], 'post', f"{HR}{started['id']}/verify/").status_code == 409  # Nothing is checked yet.
    assert count('employees') == employees
    done = verify(hr[1], started['id'])
    assert done.status_code == 200, done.content
    assert [row['title'] for row in done.json()['would']] == ['Employee record created', 'The whole intranet is open', 'Email would be sent']
    assert done.json()['joiner']['status'] == 'done' and count('employees') == employees + 1 and count('email_outbox') == 0
    me = joiner.client.get('/api/v1/me/').json()
    assert not me['is_joining'] and joiner.client.get('/api/v1/people/employees/me/').json()['date_of_birth'] == '1996-01-28'
    assert joiner.client.get(FORMS).status_code == 403
    assert create_due() == (0, 0)


def test_until_hr_has_verified_nothing_else_opens(joined, hr):
    started, joiner = joined()
    for path in ('people/colleagues/', 'people/employees/me/', 'hrms/leave/types', 'pending-work/', 'notifications/', 'recruitment/jobs/', 'onboarding/',
                 f"onboarding/{started['id']}/"):
        response = joiner.client.get(f'/api/v1/{path}')
        assert response.status_code == 403 and 'after HR has verified' in response.json()['detail'], path
    listed = hr[1].get('/api/v1/people/users/').json()
    assert str(joiner.id) not in {row['id'] for row in listed['items']} and listed['total'] == len(listed['items'])
    with pytest.raises(HttpError):  # The services refuse too, not only the web address.
        current_actor(SimpleNamespace(id=joiner.id))
    assert hr[1].get(FORMS).status_code == 403


def test_the_role_starts_with_the_verification(joined, hr):
    started, joiner = joined(role='hr')
    held = lambda: {row['key'] for row in fetch_all("""SELECT p.key FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
        WHERE up.user_id=%s""", (joiner.id,))}  # noqa: E731
    assert 'people.manage' not in held()
    joiner.fill()
    joiner.submit()
    assert verify(hr[1], started['id']).status_code == 200
    assert 'people.manage' in held() and joiner.client.get('/api/v1/me/').json()['role'] == 'hr'


def test_the_planned_day_can_be_changed_with_the_verification(joined, hr):
    started, joiner = joined()
    joiner.fill()
    joiner.submit()
    day = today() + timedelta(days=9)
    assert verify(hr[1], started['id'], joining_on=day.isoformat()).json()['joiner']['joining_on'] == day.isoformat()
    assert fetch_one('SELECT joined_on FROM employees WHERE user_id=%s', (joiner.id,))['joined_on'] == day
    # In no list and no leave before the first day.
    assert 'Ananya Rao' not in {row['name'] for row in hr[1].get('/api/v1/people/colleagues/').json()}
    with pytest.raises(HttpError, match='joining date'):
        submit_leave_request(current_actor(SimpleNamespace(id=joiner.id)), from_day=today() + timedelta(days=7), to_day=today() + timedelta(days=7), reason='Trip')


def test_answers_and_files_are_encrypted_and_every_opening_is_recorded(hr, joined):
    started, joiner = joined()
    joiner.fill()
    stored = fetch_all("SELECT value_enc FROM onboarding_answers WHERE value_enc IS NOT NULL")
    # Not the blood group: two characters can be in the encrypted text by chance.
    assert stored and not any(value in row['value_enc'] for row in stored for value in DETAILS.values() if len(value) > 5)
    assert all(b'%PDF' not in bytes(row['content']) for row in fetch_all('SELECT content FROM stored_files'))
    joiner.submit()
    file = next(row['files'][0] for row in hr[1].get(f"{HR}{started['id']}/").json()['answers'] if row['files'])
    response = hr[1].get(f"{HR}files/{file['id']}/")
    assert b''.join(response.streaming_content).startswith(b'%PDF')
    assert "sandbox" in response['Content-Security-Policy']
    assert fetch_one("SELECT actor_id FROM audit_events WHERE action='onboarding.file_opened'")['actor_id'] == hr[0].id


def test_only_what_hr_sends_back_can_be_changed(hr, joined):
    started, joiner = joined()
    joiner.fill()
    joiner.submit()
    page = hr[1].get(f"{HR}{started['id']}/").json()
    pan = next(row for row in page['answers'] if row['label'] == 'PAN card')
    check = f"{HR}{started['id']}/check/"
    assert send(hr[1], 'post', f"{HR}{started['id']}/send-back/").status_code == 400
    assert send(hr[1], 'post', check, {'answer_ids': [pan['id']], 'state': 'again'}).status_code == 400
    assert send(hr[1], 'post', check, {'answer_ids': [pan['id']], 'state': 'again', 'reason': 'Not readable'}).status_code == 200
    back = send(hr[1], 'post', f"{HR}{started['id']}/send-back/").json()
    assert back['would'][0]['detail'].endswith('Please correct your onboarding forms')
    rows = {row['label']: row for row in joiner.forms()['answers']}
    assert rows['PAN card']['can_change'] and rows['PAN card']['reason'] == 'Not readable' and not rows['Phone']['can_change']
    assert joiner.answer(rows['Phone'], value='+91 11111 11111').status_code == 409
    assert joiner.submit().status_code == 400  # Nothing was corrected yet.
    assert joiner.upload(rows['PAN card']).status_code == 409  # One file only: remove the old one first.
    assert joiner.client.delete(f"{FORMS}answers/{pan['id']}/files/{pan['files'][0]['id']}/").status_code == 200
    assert joiner.upload(rows['PAN card'], pdf('new-pan.pdf')).json()['is_corrected']
    assert joiner.submit().status_code == 200
    states = {row['label']: row['state'] for row in hr[1].get(f"{HR}{started['id']}/").json()['answers']}
    assert states['PAN card'] == 'open'


def test_a_document_can_come_later_only_where_hr_allows_it(joined):
    _, joiner = joined(is_experienced=True)
    rows = {row['label']: row for row in joiner.forms()['answers']}
    assert {'Last three salary slips', 'Relieving letter'} <= rows.keys()
    day = (today() + timedelta(days=9)).isoformat()
    assert joiner.answer(rows['Relieving letter'], later_on=day).json()['later_on'] == day
    assert joiner.answer(rows['Relieving letter'], later_on='2020-01-01').status_code == 400
    assert joiner.answer(rows['PAN card'], later_on=day).status_code == 400


@pytest.mark.parametrize('fills,value', [
    ('date_of_birth', '2999-01-01'), ('date_of_birth', 'yesterday'), ('phone', 'call me'), ('blood_group', 'Z'), ('name', 'x' * 300)])
def test_wrong_answers_are_refused(joined, fills, value):
    joiner = joined()[1]
    row = next(row for row in joiner.forms()['answers'] if row['fills'] == fills)
    assert joiner.answer(row, value=value).status_code == 400


def test_files_are_checked_by_content(joined):
    joiner = joined()[1]
    row = next(row for row in joiner.forms()['answers'] if row['label'] == 'PAN card')
    for file in (SimpleUploadedFile('pan.pdf', b'MZ not a pdf'), SimpleUploadedFile('pan.exe', b'MZ')):
        assert joiner.upload(row, file).status_code == 400
    assert joiner.upload(row, SimpleUploadedFile('big.pdf', b'%PDF-' + b'0' * (7 * 1024 * 1024))).status_code == 413


def test_one_new_joiner_never_reaches_the_forms_of_another(joined):
    one, two = joined()[1], joined(name='Vikram Shah', email='vikram@mail.example')[1]
    foreign = next(row for row in two.forms()['answers'] if row['fills'] == 'phone')
    assert one.answer(foreign, value='+91 11111 11111').status_code == 404


# ---------- the page with the first password ----------
def test_the_first_password_is_shown_once(begin, hr):
    started = begin()[1]['joiner']
    page = welcome_page(hr[1], started['id'])
    assert len(page.password().json()['password']) == 23 and page.password().json()['password'] is None
    send(hr[1], 'post', f"{HR}{started['id']}/send/")  # A new link and password: the old link ends.
    assert page.open().status_code == 404 and page.password().status_code == 404
    assert welcome_page(hr[1], started['id']).password().json()['password']


def practice_key(client, onboarding_id):
    return send(client, 'post', f'{HR}{onboarding_id}/practice-link/').json()['path'].split('#')[1]


def test_a_changed_an_old_and_a_stopped_link_open_nothing(hr, begin):
    started = begin()[1]['joiner']
    key = practice_key(hr[1], started['id'])
    assert Welcome(key).open().json()['company_email'] == 'ananya.rao@example.test'
    assert Welcome(key[:-2] + 'xx').open().status_code == 404
    execute("UPDATE onboardings SET link_until=now()-interval '1 minute'")
    assert Welcome(key).open().status_code == 404 and Welcome(key).password().status_code == 404
    execute("UPDATE onboardings SET link_until=now()+interval '1 day',status='stopped',stopped_at=now()")
    assert Welcome(key).open().status_code == 404


def test_links_cannot_be_guessed_quickly(hr, begin):
    page = Welcome(practice_key(hr[1], begin()[1]['joiner']['id']) + 'x')
    assert 429 in [page.open().status_code for _ in range(62)]


# ---------- who may do what ----------
def test_admins_and_managers_do_not_see_documents(begin, staff):
    started = begin()[1]['joiner']
    for role in ('admin', 'employee'):
        client = staff(role=role)[1]
        assert client.get(HR).status_code == 403 and client.get(f"{HR}{started['id']}/").status_code == 403
        assert send(client, 'post', f"{HR}{started['id']}/practice-link/").status_code == 403


def test_the_access_can_be_given_to_others_but_accounts_also_need_people_manage(joined, offered, staff):
    started, joiner = joined()
    joiner.fill()
    joiner.submit()
    client = staff(role='employee', permissions={'onboarding.manage', 'candidates.manage'})[1]
    rows = [{key: value for key, value in row.items() if key != 'fills'} for row in client.get(HR + 'form/').json()]
    assert send(client, 'put', HR + 'form/', {'questions': rows}).status_code == 200
    assert client.get(HR).json()['can_start'] is False
    assert verify(client, started['id']).status_code == 403
    assert send(client, 'post', HR, {'application_id': str(offered(email='b@mail.example', step='accepted')), 'company_name': 'b',
                                     'is_experienced': False}).status_code == 403


def test_accepting_an_offer_starts_nothing_by_itself(hr, offered, begin):
    application = offered()
    accepted = send(hr[1], 'post', f'/api/v1/recruitment/applications/{application}/offer-answer/', {'request_id': str(uuid4()), 'answer': 'accepted'})
    assert accepted.json() == {'step': 'accepted'} and count('onboardings') == 0
    assert [row['application_id'] for row in hr[1].get(HR).json()['to_start']] == [str(application)]
    begin(application=application)
    assert hr[1].get(HR).json()['to_start'] == []
    again = send(hr[1], 'post', HR, {'application_id': str(application), 'company_name': 'other', 'is_experienced': False})
    assert again.status_code == 409


def test_somebody_who_was_not_hired_in_the_ats(hr):
    values = {'full_name': 'Vikram Shah', 'job_title': 'Designer', 'contact_email': 'vikram@mail.example', 'company_name': 'vikram.shah', 'is_experienced': True}
    answer = send(hr[1], 'post', HR, {**values, 'create_google': False}).json()
    assert answer['would'][0]['title'] == 'Google account would not be created' and answer['joiner']['google_by_hand']
    same = send(hr[1], 'post', HR, {**values, 'company_name': 'vikram.s', 'contact_email': 'VIKRAM@mail.example'})
    assert same.status_code == 409 and 'is already open' in same.json()['detail']


def test_a_used_address_is_refused_and_another_one_suggested(hr, begin):
    begin()
    path = f'{HR}address/'
    assert hr[1].get(path, {'name': 'ananya.rao'}).json()['free'] is False
    assert hr[1].get(path, {'full_name': 'Ananya Rao'}).json()['email'] == 'ananya.rao2@example.test'
    second = send(hr[1], 'post', HR, {'full_name': 'Ananya Rao', 'job_title': 'Analyst', 'contact_email': 'a2@mail.example',
                                      'company_name': 'ananya.rao', 'is_experienced': False})
    assert second.status_code == 409 and 'Choose another address' in second.json()['detail']


def test_the_address_of_a_colleague_is_never_given_away(hr, staff):
    path = f'{HR}address/'
    assert hr[1].get(path, {'name': 'old.colleague'}).json()['free'] is True
    colleague = staff('employee', permissions=set())[0]
    execute('UPDATE users SET email=%s WHERE id=%s', ('old.colleague@example.test', colleague.id))
    assert hr[1].get(path, {'name': 'old.colleague'}).json()['free'] is False
    assert hr[1].get(path, {'full_name': 'Old Colleague'}).json()['email'] == 'old.colleague2@example.test'
    execute('UPDATE users SET is_active=false WHERE id=%s', (colleague.id,))
    assert hr[1].get(path, {'name': 'old.colleague'}).json()['free'] is False


# ---------- stop and delete ----------
def test_did_not_join_closes_the_form_and_deletes_the_documents_after_thirty_days(hr, begin):
    application, answer = begin()
    joiner = Joiner(answer['joiner']['id'])
    joiner.fill()
    stopped = send(hr[1], 'post', f'/api/v1/recruitment/applications/{application}/joining/', {'request_id': str(uuid4()), 'result': 'did_not_join'})
    assert stopped.status_code == 200, stopped.content
    assert joiner.client.get('/api/v1/me/').status_code == 401
    assert upkeep.clean_up() == (0, 0) and count('stored_files') > 0
    execute("UPDATE onboardings SET stopped_at=now()-interval '31 days'")
    people, deleted = upkeep.clean_up()
    assert people == 1 and deleted > 0 and count('stored_files') == count('onboarding_files') == 0
    assert fetch_one('SELECT COUNT(value_enc) AS n FROM onboarding_answers')['n'] == 0


def test_somebody_who_comes_after_all_gets_the_same_address_again(hr, begin):
    values = {'full_name': 'Vikram Shah', 'job_title': 'Designer', 'contact_email': 'vikram@mail.example', 'company_name': 'vikram.shah', 'is_experienced': False}
    first = send(hr[1], 'post', HR, values).json()['joiner']
    old = Joiner(first['id'])
    assert send(hr[1], 'post', f"{HR}{first['id']}/stop/").json()['joiner']['status'] == 'stopped'
    assert send(hr[1], 'post', HR, {**values, 'contact_email': 'somebody.else@mail.example'}).status_code == 409
    second = send(hr[1], 'post', HR, values)
    assert second.status_code == 200, second.content
    assert Joiner(second.json()['joiner']['id']).id == old.id


# ---------- the questions ----------
def test_hr_edits_the_form_and_sent_forms_stay_as_they_were(hr, joined):
    _, joiner = joined()
    rows = hr[1].get(HR + 'form/').json()
    question = {'section': 'details', 'label': 'T-shirt size', 'kind': 'choice', 'choices': ['S', 'M'], 'is_required': True}
    plain = [{key: value for key, value in row.items() if key != 'fills'} for row in rows if row['label'] != 'PAN card']
    saved = send(hr[1], 'put', HR + 'form/', {'questions': [*plain, question]})
    assert saved.status_code == 200, saved.content
    assert [row['label'] for row in saved.json() if row['section'] == 'details'][-1] == 'T-shirt size'
    labels = {row['label'] for row in joiner.forms()['answers']}
    assert 'PAN card' in labels and 'T-shirt size' not in labels
    without_name = [row for row in plain if row['label'] != 'Full name']
    assert send(hr[1], 'put', HR + 'form/', {'questions': without_name}).status_code == 400
    file = {'section': 'details', 'label': 'Signature', 'kind': 'file'}
    assert send(hr[1], 'put', HR + 'form/', {'questions': [*plain, file]}).status_code == 400
    number = {'section': 'documents', 'label': 'PAN number', 'kind': 'text'}
    assert send(hr[1], 'put', HR + 'form/', {'questions': [*plain, number]}).status_code == 200


def test_production_shows_nothing_until_the_switch_is_on(hr, offered, settings):
    settings.ONBOARDING_MODE = 'off'
    application = offered(step='accepted')
    assert 'onboarding.manage' not in hr[1].get('/api/v1/me/').json()['permissions']
    assert hr[1].get(HR).status_code == 404
    assert send(hr[1], 'post', HR, {'application_id': str(application), 'company_name': 'a', 'is_experienced': False}).status_code == 404
    assert count('onboardings') == 0
