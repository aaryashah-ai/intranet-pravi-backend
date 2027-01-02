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
from .conftest import ALL_FORMS, DETAILS, FORMS, HR, Joiner, Welcome, forms_of, pdf, send, verify, welcome_page

pytestmark = pytest.mark.django_db

SOON = (today() + timedelta(days=30)).isoformat()


QUESTION = {'label': 'T-shirt size', 'kind': 'choice', 'choices': ['S', 'M'], 'is_required': True}
FILE = {'label': 'Signed policy', 'kind': 'file', 'is_required': True, 'max_files': 2}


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
        'Google account would be created', 'Intranet login created, for the forms only', 'Email would be sent']
    assert started['status'] == 'sent' and started['company_email'] == 'ananya.rao@example.test'
    joiner = Joiner(started['id'])
    me = joiner.client.get('/api/v1/me/').json()
    assert me['is_joining'] and me['permissions'] == []
    forms = joiner.forms()
    known = {row['fills']: row['value'] for row in forms['answers'] if row['fills']}
    assert known['name'] == 'Ananya Rao' and known['phone'] == '+91 90000 00000'
    assert list(dict.fromkeys(row['form'] for row in forms['answers'])) == ['Personal details', 'Documents']
    assert 'Last three salary slips' not in {row['label'] for row in forms['answers']}  # Its form was not added.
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
    # No pop-up: the page of the new joiner changes by itself.
    back = send(hr[1], 'post', f"{HR}{started['id']}/send-back/").json()
    assert back['would'] == [] and joiner.forms()['status'] == 'sent_back'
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
    told = {row['title'] for row in fetch_all('SELECT title FROM notifications WHERE user_id=%s', (hr[0].id,))}
    assert told == {'Ananya Rao sent their details for verification', 'Ananya Rao sent the corrected details for verification'}


def test_a_document_can_come_later_only_where_hr_allows_it(joined):
    _, joiner = joined(names=ALL_FORMS)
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
    ids = forms_of(client)
    assert send(client, 'post', HR + 'forms/', {'name': 'Laptop', 'questions': [QUESTION]}).status_code == 200
    assert client.get(HR).json()['can_start'] is False
    assert verify(client, started['id']).status_code == 403
    assert send(client, 'post', HR, {'application_id': str(offered(email='b@mail.example', step='accepted')), 'company_name': 'b', 'joining_on': SOON,
                                     'forms': ids}).status_code == 403


def test_accepting_an_offer_starts_nothing_by_itself(hr, offered, begin):
    application = offered()
    accepted = send(hr[1], 'post', f'/api/v1/recruitment/applications/{application}/offer-answer/', {'request_id': str(uuid4()), 'answer': 'accepted'})
    assert accepted.json() == {'step': 'accepted'} and count('onboardings') == 0
    assert [row['application_id'] for row in hr[1].get(HR).json()['to_start']] == [str(application)]
    begin(application=application)
    assert hr[1].get(HR).json()['to_start'] == []
    again = send(hr[1], 'post', HR, {'application_id': str(application), 'company_name': 'other', 'joining_on': SOON, 'forms': forms_of(hr[1])})
    assert again.status_code == 409


def test_somebody_who_was_not_hired_in_the_ats(hr):
    values = {'full_name': 'Vikram Shah', 'job_title': 'Designer', 'contact_email': 'vikram@mail.example', 'company_name': 'vikram.shah', 'joining_on': SOON,
              'forms': forms_of(hr[1])}
    answer = send(hr[1], 'post', HR, {**values, 'create_google': False}).json()
    assert answer['would'][0]['title'] == 'Google account would not be created' and answer['joiner']['google_by_hand']
    same = send(hr[1], 'post', HR, {**values, 'company_name': 'vikram.s', 'joining_on': SOON, 'contact_email': 'VIKRAM@mail.example'})
    assert same.status_code == 409 and 'is already open' in same.json()['detail']


def test_no_address_is_made_from_a_name_of_one_word(hr):
    assert hr[1].get(f'{HR}address/', {'full_name': 'Madonna'}).json()['email'] is None


def test_a_used_address_is_refused_and_another_one_suggested(hr, begin):
    begin()
    path = f'{HR}address/'
    assert hr[1].get(path, {'name': 'ananya.rao'}).json()['free'] is False
    assert hr[1].get(path, {'full_name': 'Ananya Rao'}).json()['email'] == 'ananya.rao2@example.test'
    second = send(hr[1], 'post', HR, {'full_name': 'Ananya Rao', 'job_title': 'Analyst', 'contact_email': 'a2@mail.example',
                                      'company_name': 'ananya.rao', 'joining_on': SOON, 'forms': forms_of(hr[1])})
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
    values = {'full_name': 'Vikram Shah', 'job_title': 'Designer', 'contact_email': 'vikram@mail.example', 'company_name': 'vikram.shah', 'joining_on': SOON,
              'forms': forms_of(hr[1])}
    first = send(hr[1], 'post', HR, values).json()['joiner']
    old = Joiner(first['id'])
    assert send(hr[1], 'post', f"{HR}{first['id']}/stop/").json()['joiner']['status'] == 'stopped'
    assert send(hr[1], 'post', HR, {**values, 'contact_email': 'somebody.else@mail.example'}).status_code == 409
    second = send(hr[1], 'post', HR, values)
    assert second.status_code == 200, second.content
    assert Joiner(second.json()['joiner']['id']).id == old.id


# ---------- the form templates ----------
def template(client, name):
    return next(form for form in client.get(HR + 'forms/').json() if form['name'] == name)


def test_a_new_joiner_gets_the_forms_that_hr_adds_in_that_order(hr, begin):
    made = send(hr[1], 'post', HR + 'forms/', {'name': 'Laptop and policy', 'questions': [QUESTION, FILE]})
    assert made.status_code == 200, made.content
    # Questions and files are in one form, and it is only given to whom HR adds it for.
    assert [row['kind'] for row in made.json()['questions']] == ['choice', 'file'] and made.json()['is_default'] is False
    ids = [{'id': made.json()['id']}, *forms_of(hr[1], 'Personal details')]
    joiner = Joiner(begin(forms=ids)[1]['joiner']['id'])
    answers = joiner.forms()['answers']
    assert list(dict.fromkeys(row['form'] for row in answers)) == ['Laptop and policy', 'Personal details']
    assert joiner.answer(answers[0], value='M').status_code == 200 and joiner.upload(answers[1]).status_code == 200
    joiner.fill()
    assert joiner.submit().status_code == 200


def test_the_whole_way_without_the_personal_details(hr, begin):
    only = send(hr[1], 'post', HR + 'forms/', {'name': 'Size', 'questions': [QUESTION]}).json()['id']
    started = begin(forms=[{'id': only}])[1]['joiner']
    joiner = Joiner(started['id'])
    assert joiner.answer(joiner.forms()['answers'][0], value='S').status_code == 200 and joiner.submit().status_code == 200
    assert verify(hr[1], started['id']).status_code == 200
    assert joiner.client.get('/api/v1/people/employees/me/').json()['name'] == 'Ananya Rao'


def test_sent_forms_stay_as_they_were(hr, joined):
    _, joiner = joined()
    form = template(hr[1], 'Documents')
    kept = [row for row in form['questions'] if row['label'] != 'PAN card']
    changed = {'name': 'Papers', 'is_default': False, 'questions': [{**kept[0], 'label': 'Photo ID'}, *kept[1:], QUESTION]}
    saved = send(hr[1], 'put', f"{HR}forms/{form['id']}/", changed)
    assert saved.status_code == 200, saved.content
    assert [row['label'] for row in saved.json()['questions']][::len(kept)] == ['Photo ID', 'T-shirt size']
    assert template(hr[1], 'Papers') == saved.json()
    assert hr[1].delete(f"{HR}forms/{form['id']}/").status_code == 204 and 'Papers' not in {row['name'] for row in hr[1].get(HR + 'forms/').json()}
    answers = joiner.forms()['answers']
    assert 'Documents' in {row['form'] for row in answers} and 'PAN card' in {row['label'] for row in answers}
    assert not {'T-shirt size', 'Photo ID'} & {row['label'] for row in answers}
    joiner.fill()
    assert joiner.submit().status_code == 200


def test_a_question_for_the_employee_record_can_be_in_any_form_and_is_asked_once(hr, begin):
    phone = {'fills': 'phone', 'label': 'Mobile number', 'kind': 'text'}  # The field decides the kind.
    blood = {'fills': 'blood_group', 'label': 'Blood group', 'kind': 'text'}
    made = send(hr[1], 'post', HR + 'forms/', {'name': 'Short form', 'questions': [phone, blood]}).json()
    assert [row['kind'] for row in made['questions']] == ['phone', 'choice'] and 'AB+' in made['questions'][1]['choices']
    answers = begin(forms=[{'id': made['id']}, *forms_of(hr[1])])[1]['joiner']['answers']
    assert [row['label'] for row in answers if row['fills'] == 'phone'] == ['Mobile number']
    assert next(row['value'] for row in answers if row['fills'] == 'phone') == '+91 90000 00000'
    twice = send(hr[1], 'post', HR + 'forms/', {'name': 'Twice', 'questions': [phone, {**phone, 'label': 'Phone'}]}).json()
    assert [row['fills'] for row in twice['questions']] == ['phone', None]
    # A removed one can be asked for again.
    again = send(hr[1], 'put', f"{HR}forms/{made['id']}/", {'name': 'Short form', 'questions': [phone]})
    assert again.status_code == 200 and again.json()['questions'][0]['id'] != made['questions'][0]['id']


def fields(form):
    return {row['label']: (row['fills'], row['kind']) for row in form['questions']}


def test_the_name_of_a_question_decides_where_its_answer_goes(hr):
    ask = lambda label, kind='text', **values: {'label': label, 'kind': kind, **values}  # noqa: E731
    questions = [ask('Date-of-birth'), ask('Full name (as in the passport)'), ask('Mobile number'), ask('Phone', 'choice', choices=['iPhone', 'Android']),
                 ask('Address', 'file'), ask('Hobby')]
    form = send(hr[1], 'post', HR + 'forms/', {'name': 'Mixed', 'questions': questions}).json()
    assert fields(form) == {'Date-of-birth': ('date_of_birth', 'date'), 'Full name (as in the passport)': ('name', 'text'), 'Mobile number': ('phone', 'phone'),
                            'Phone': (None, 'choice'), 'Address': (None, 'file'), 'Hobby': (None, 'text')}
    # The name of the father must not become the name of the employee, and a phone number can move to another question.
    rows = {row['label']: row for row in form['questions']}
    changed = [{**rows['Full name (as in the passport)'], 'label': 'Name of the father'}, ask('Phone number'), {**rows['Mobile number'], 'label': 'Second number'}]
    saved = send(hr[1], 'put', f"{HR}forms/{form['id']}/", {'name': 'Mixed', 'questions': changed})
    assert saved.status_code == 200, saved.content
    assert fields(saved.json()) == {'Name of the father': (None, 'text'), 'Phone number': ('phone', 'phone'), 'Second number': (None, 'phone')}


# ---------- a form for one person ----------
def test_a_form_changed_for_one_person_leaves_the_template_as_it_is(hr, begin, boss):
    before = hr[1].get(HR + 'forms/').json()
    details = template(hr[1], 'Personal details')
    name, *others = details['questions']
    own = {'id': details['id'], 'name': 'About Ananya', 'questions': [{**name, 'help': 'As in the passport'}, *others[:2], QUESTION]}
    extra = {'name': 'Laptop', 'questions': [{'label': 'Which laptop?', 'kind': 'text'}]}
    started = begin(forms=[extra, own])[1]['joiner']
    joiner = Joiner(started['id'])
    answers = joiner.forms()['answers']
    assert [(row['form'], row['label']) for row in answers] == [('Laptop', 'Which laptop?')] + [
        ('About Ananya', row['label']) for row in own['questions']]
    assert answers[1]['help'] == 'As in the passport' and answers[1]['fills'] == 'name'
    assert hr[1].get(HR + 'forms/').json() == before
    # The next one gets the template again.
    other = begin(name='Kiran Shah', email='kiran@mail.example', names=('Personal details',))[1]['joiner']
    assert [row['label'] for row in other['answers']] == [row['label'] for row in details['questions']]
    # Every answer is on the page of the employee, also those without a field in the record.
    joiner.fill_details()
    assert joiner.answer(answers[0], value='Mac').status_code == 200 and joiner.answer(answers[-1], value='S').status_code == 200
    assert joiner.submit().status_code == 200
    done = verify(hr[1], started['id'])
    assert done.status_code == 200, done.content
    employee = fetch_one('SELECT employee_id FROM onboardings WHERE id=%s', (started['id'],))['employee_id']
    page = hr[1].get(f'{HR}employees/{employee}/').json()
    assert [(row['label'], row['value']) for row in page['answers']] == [('Which laptop?', 'Mac'), ('T-shirt size', 'S')]


def test_wrong_forms_for_one_person_are_refused(hr, offered):
    form, other = template(hr[1], 'Documents'), template(hr[1], 'Personal details')
    values = {'application_id': str(offered(step='accepted')), 'company_name': 'ananya.rao', 'joining_on': SOON}
    start = lambda *forms: send(hr[1], 'post', HR, {**values, 'forms': forms}).status_code  # noqa: E731
    assert start({}) == 422 and start({'name': 'x'}) == 422 and start({'id': form['id'], 'questions': [QUESTION]}) == 422
    assert start({'name': 'x', 'questions': []}) == 422 and start({'name': 'x', 'questions': [{**QUESTION, 'choices': ['S']}]}) == 400
    assert start({'id': form['id'], 'name': 'x', 'questions': other['questions'][:1]}) == 409  # Questions of another form.
    assert start({'id': form['id']}, {'name': 'documents', 'questions': [QUESTION]}) == 400
    assert count('onboardings') == 0 and count('onboarding_forms') == 3


def test_wrong_templates_are_refused(hr):
    form, other = template(hr[1], 'Documents'), template(hr[1], 'Personal details')
    path = f"{HR}forms/{form['id']}/"
    save = lambda **values: send(hr[1], 'put', path, {'name': 'Documents', 'questions': form['questions'], **values}).status_code  # noqa: E731
    assert save(name='personal DETAILS') == 409 and save(name=' ') == 422 and save(questions=[]) == 422
    assert save(questions=[{**form['questions'][0], 'kind': 'text'}]) == 400
    assert save(questions=other['questions'][:1]) == 409  # A question of another form.
    assert save(questions=[{**QUESTION, 'choices': ['S', 'S']}]) == 400
    assert template(hr[1], 'Documents') == form
    assert send(hr[1], 'put', f'{HR}forms/{uuid4()}/', {'name': 'x', 'questions': [QUESTION]}).status_code == 404


def test_somebody_needs_at_least_one_form_and_no_removed_one(hr, offered):
    values = {'application_id': str(offered(step='accepted')), 'company_name': 'ananya.rao', 'joining_on': SOON}
    ids = forms_of(hr[1])
    assert send(hr[1], 'post', HR, values).status_code == 422 and send(hr[1], 'post', HR, {**values, 'forms': []}).status_code == 422
    assert send(hr[1], 'post', HR, {**values, 'forms': [ids[0], ids[0]]}).status_code == 409
    assert hr[1].delete(f"{HR}forms/{ids[0]['id']}/").status_code == 204
    assert send(hr[1], 'post', HR, {**values, 'forms': ids}).status_code == 409 and count('onboardings') == 0
    assert send(hr[1], 'post', HR, {**values, 'forms': ids[1:]}).status_code == 200


def test_templates_need_the_access(staff):
    client = staff(role='admin')[1]
    assert client.get(HR + 'forms/').status_code == 403
    assert send(client, 'post', HR + 'forms/', {'name': 'x', 'questions': [QUESTION]}).status_code == 403
    assert client.delete(f'{HR}forms/{uuid4()}/').status_code == 403


def test_production_shows_nothing_until_the_switch_is_on(hr, offered, settings):
    application, ids = offered(step='accepted'), forms_of(hr[1])
    settings.ONBOARDING_MODE = 'off'
    assert 'onboarding.manage' not in hr[1].get('/api/v1/me/').json()['permissions']
    assert hr[1].get(HR).status_code == 404
    assert send(hr[1], 'post', HR, {'application_id': str(application), 'company_name': 'a', 'joining_on': SOON, 'forms': ids}).status_code == 404
    assert count('onboardings') == 0


def test_a_start_needs_the_joining_date(hr):
    values = {'full_name': 'Vikram Shah', 'job_title': 'Designer', 'contact_email': 'vikram@mail.example', 'company_name': 'vikram.shah',
              'forms': forms_of(hr[1])}
    refused = send(hr[1], 'post', HR, values)
    assert refused.status_code == 400 and refused.json()['detail'] == 'Choose the joining date'


def joined_at(application):
    return fetch_one('SELECT joined_at FROM applications WHERE id=%s', (application,))['joined_at']


def test_a_verified_joiner_counts_as_joined_once_the_day_has_passed(begin, hr):
    application, answer = begin()
    joiner = Joiner(answer['joiner']['id'])
    joiner.fill()
    joiner.submit()
    assert upkeep.count_joined() == 0
    assert verify(hr[1], answer['joiner']['id']).status_code == 200
    assert joined_at(application) is None and upkeep.count_joined() == 0  # The day is still ahead.
    execute('UPDATE applications SET joining_on=%s WHERE id=%s', (today(), application))
    assert upkeep.count_joined() == 0  # On the day itself HR can still say that they did not come.
    execute('UPDATE applications SET joining_on=%s WHERE id=%s', (today() - timedelta(days=1), application))
    assert upkeep.count_joined() == 1 and joined_at(application) and upkeep.count_joined() == 0


def test_verifying_on_the_joining_day_records_it_at_once(begin, hr):
    application, answer = begin(joining_on=today().isoformat())
    joiner = Joiner(answer['joiner']['id'])
    joiner.fill()
    joiner.submit()
    assert joined_at(application) is None
    assert verify(hr[1], answer['joiner']['id']).status_code == 200
    assert joined_at(application)
