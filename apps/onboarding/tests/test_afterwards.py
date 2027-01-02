"""Nobody forgets: the to-do list of HR, promised documents, wording of the emails, and what happens when HR people leave."""
from datetime import timedelta

import pytest

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.onboarding.services import upkeep
from apps.onboarding.services.accounts import create_due
from apps.people.services.common import today
from .conftest import ALL_FORMS, HR, Joiner, pdf, send, verify
from .test_live import mail

pytestmark = pytest.mark.django_db
MINE = '/api/v1/my-documents/'
EMAILS = '/api/v1/recruitment/automatic-emails/'


def todo(client):
    return {row['kind']: row for row in client.get('/api/v1/recruitment/todo/').json() if row['kind'].startswith('onboarding')}


def told(user_id):
    return [row['title'] for row in fetch_all("SELECT title FROM notifications WHERE user_id=%s AND kind='onboarding' ORDER BY created_at", (user_id,))]


def promise(joiner):
    """Fill in everything, but the relieving letter comes later."""
    letter = next(row for row in joiner.forms()['answers'] if row['label'] == 'Relieving letter')
    assert joiner.answer(letter, later_on=(today() + timedelta(days=10)).isoformat()).status_code == 200
    for row in joiner.forms()['answers']:
        if row['kind'] == 'file' and row['is_required'] and row['id'] != letter['id']:
            assert joiner.upload(row).status_code == 200
    return letter


@pytest.fixture
def working(hr, begin):
    """Somebody experienced who was verified while the relieving letter is still missing."""
    started = begin(names=ALL_FORMS)[1]['joiner']
    joiner = Joiner(started['id'])
    letter = promise(joiner)
    joiner.fill_details()
    assert joiner.submit().status_code == 200
    assert verify(hr[1], started['id']).status_code == 200
    return started, joiner, letter


def upload(joiner, letter):
    return joiner.client.post(f"{MINE}{letter['id']}/files/", {'file': pdf('letter.pdf')})


# ---------- to-do ----------
def test_every_kind_of_work_has_a_line_until_it_is_done(hr, offered, begin):
    application = offered(step='accepted')
    assert todo(hr[1])['onboarding_start']['candidate_name'] == 'Ananya Rao'
    started = begin(application=application)[1]['joiner']
    assert todo(hr[1]) == {}
    execute('UPDATE onboardings SET due_on=current_date-2')
    late = todo(hr[1])['onboarding_late']
    assert (late['onboarding_id'], late['count'], late['job_id'], late['job_title']) == (started['id'], 1, None, 'Analyst')
    joiner = Joiner(started['id'])
    joiner.fill()
    joiner.submit()
    assert list(todo(hr[1])) == ['onboarding_verify']
    verify(hr[1], started['id'])
    assert todo(hr[1]) == {}


def test_a_failed_account_is_on_the_list(live, hr, begin):
    begin()
    live.users['ananya.rao@example.test'] = {'id': 'other'}
    assert create_due() == (0, 1) and list(todo(hr[1])) == ['onboarding_help']


def test_only_people_with_the_access_have_these_lines(begin, staff):
    begin()
    execute('UPDATE onboardings SET due_on=current_date-2')
    assert todo(staff(role='admin')[1]) == {} and todo(staff(role='employee')[1]) == {}


# ---------- HR leaves ----------
def test_all_of_hr_takes_over_when_somebody_leaves(hr, staff, begin):
    started = begin()[1]['joiner']
    execute('UPDATE onboardings SET due_on=current_date-2')
    colleague, client = staff()
    assert todo(client) == {}
    execute('UPDATE users SET is_active=false WHERE id=%s', (hr[0].id,))
    assert list(todo(client)) == ['onboarding_late']
    joiner = Joiner(started['id'])
    joiner.fill()
    joiner.submit()
    assert told(colleague.id) == ['Ananya Rao sent their details for verification'] and told(hr[0].id) == []
    # Whoever works on it first is in charge from then on.
    third = staff()
    answer = client.get(f"{HR}{started['id']}/").json()['answers'][0]
    assert send(client, 'post', f"{HR}{started['id']}/check/", {'answer_ids': [answer['id']], 'state': 'ok'}).status_code == 200
    assert fetch_one('SELECT hr_id FROM onboardings')['hr_id'] == colleague.id
    assert todo(third[1]) == {} and list(todo(client)) == ['onboarding_verify']


def test_super_admins_take_over_when_there_is_no_hr_left(hr, staff, begin):
    begin()
    execute('UPDATE onboardings SET due_on=current_date-2')
    boss = staff(role='super_admin')[1]
    assert todo(boss) == {}
    execute("DELETE FROM user_permissions WHERE user_id=%s", (hr[0].id,))
    assert list(todo(boss)) == ['onboarding_late']


# ---------- documents ----------
def test_a_promised_document_is_uploaded_and_checked_after_the_start(working, hr):
    started, joiner, letter = working
    mine = {row['label']: row for row in joiner.client.get(MINE).json()}
    assert mine['Relieving letter']['can_change'] and not mine['PAN card']['can_change'] and mine['PAN card']['files']
    assert joiner.client.post(f"{MINE}{mine['PAN card']['id']}/files/", {'file': pdf()}).status_code == 409
    execute('UPDATE onboarding_answers SET later_on=current_date-1 WHERE id=%s', (letter['id'],))
    assert list(todo(hr[1])) == ['onboarding_missing']

    saved = upload(joiner, letter)
    assert saved.status_code == 200 and saved.json()['state'] == 'open' and saved.json()['later_on'] is None
    assert list(todo(hr[1])) == ['onboarding_document'] and any(title.startswith('Ananya Rao uploaded a document: ') for title in told(hr[0].id))

    path = f"{HR}{started['id']}/check/"
    assert send(hr[1], 'post', path, {'answer_ids': [letter['id']], 'state': 'again', 'reason': 'Blurred'}).status_code == 200
    assert 'Please upload this document again: Relieving letter' in told(joiner.id) and todo(hr[1]) == {}
    row = next(row for row in joiner.client.get(MINE).json() if row['id'] == letter['id'])
    assert row['reason'] == 'Blurred' and row['can_change']
    left = joiner.client.delete(f"{MINE}{letter['id']}/files/{row['files'][0]['id']}/")
    assert left.status_code == 200 and upload(joiner, letter).status_code == 200
    assert send(hr[1], 'post', path, {'answer_ids': [letter['id']], 'state': 'ok'}).status_code == 200
    assert upload(joiner, letter).status_code == 409 and todo(hr[1]) == {}


def test_after_the_start_only_documents_can_be_checked(working, hr):
    started = working[0]
    answers = hr[1].get(f"{HR}{started['id']}/").json()['answers']
    name = next(row for row in answers if row['fills'] == 'name')
    assert send(hr[1], 'post', f"{HR}{started['id']}/check/", {'answer_ids': [name['id']], 'state': 'again', 'reason': 'x'}).status_code == 409


def test_documents_are_for_their_owner_and_hr_only(working, hr, staff, begin):
    _, joiner, letter = working
    file = next(row['files'][0] for row in joiner.client.get(MINE).json() if row['files'])
    assert joiner.client.get(f"{MINE}files/{file['id']}/").status_code == 200
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='onboarding.file_opened' AND actor_id=%s", (joiner.id,))['n'] == 1
    stranger = staff(role='admin')[1]
    assert stranger.get(MINE).json() == [] and stranger.get(f"{MINE}files/{file['id']}/").status_code == 404
    assert stranger.post(f"{MINE}{letter['id']}/files/", {'file': pdf()}).status_code == 404
    # Another new joiner is not let in at all before HR has verified them.
    other = Joiner(begin(name='Vikram Shah', email='vikram@mail.example')[1]['joiner']['id'])
    assert other.client.get(MINE).status_code == 403

    employee = fetch_one('SELECT employee_id FROM onboardings WHERE employee_id IS NOT NULL')['employee_id']
    assert len(hr[1].get(f'{HR}employees/{employee}/').json()['documents']) == len(joiner.client.get(MINE).json())
    assert stranger.get(f'{HR}employees/{employee}/').status_code == 403
    hired_before = fetch_one('SELECT id FROM employees WHERE id<>%s', (employee,))['id']
    assert hr[1].get(f'{HR}employees/{hired_before}/').json() == {'onboarding_id': None, 'documents': [], 'answers': []}


def test_documents_with_the_website_role(become, working, hr):  # noqa: F811
    _, joiner, letter = working
    become('pravi_app')
    assert upload(joiner, letter).status_code == 200
    file = next(row['files'][0] for row in joiner.client.get(MINE).json() if row['id'] == letter['id'])
    assert joiner.client.get(f"{MINE}files/{file['id']}/").status_code == 200 and list(todo(hr[1])) == ['onboarding_document']


def test_nobody_has_documents_while_onboarding_is_off(working, settings):
    settings.ONBOARDING_MODE = 'off'
    assert working[1].client.get(MINE).json() == []


def test_a_promised_document_is_asked_for_every_day_from_its_day(live, hr, begin, become):  # noqa: F811
    started = begin(names=ALL_FORMS)[1]['joiner']
    create_due()
    joiner = Joiner(started['id'])
    letter = promise(joiner)
    joiner.fill_details()
    joiner.submit()
    assert verify(hr[1], started['id']).status_code == 200
    assert upkeep.remind_documents() == 0  # Its day has not come.
    execute('UPDATE onboarding_answers SET later_on=current_date WHERE id=%s', (letter['id'],))
    become('pravi_jobs')
    assert (upkeep.remind_documents(), upkeep.remind_documents()) == (1, 0)
    become('pravi_app')
    execute('RESET ROLE')
    assert told(joiner.id).count('Please upload this document: Relieving letter') == 1


# ---------- documents that are not there ----------
def owing(hr, begin, missing=2):
    """Somebody who sends the forms without the last documents, and is verified like that."""
    started = begin(names=ALL_FORMS)[1]['joiner']
    create_due()
    joiner = Joiner(started['id'])
    required = [row for row in joiner.forms()['answers'] if row['kind'] == 'file' and row['is_required']]
    for row in required[:-missing]:
        assert joiner.upload(row).status_code == 200
    joiner.fill_details()
    assert joiner.submit().status_code == 200
    return started, joiner, required[-missing:]


def test_a_missing_document_holds_nobody_up(hr, begin):  # noqa: F811
    started, joiner, missing = owing(hr, begin)
    page = hr[1].get(f"{HR}{started['id']}/").json()
    assert page['status'] == 'to_verify'
    # What is there still has to be checked.
    assert send(hr[1], 'post', f"{HR}{started['id']}/verify/").status_code == 409
    there = [row['id'] for row in page['answers'] if row['files'] or row['value']]
    assert send(hr[1], 'post', f"{HR}{started['id']}/check/", {'answer_ids': there, 'state': 'ok'}).status_code == 200
    done = send(hr[1], 'post', f"{HR}{started['id']}/verify/")
    assert done.status_code == 200, done.content
    assert done.json()['would'][-1]['detail'] == ', '.join(row['label'] for row in missing)
    assert joiner.client.get('/api/v1/me/').json()['is_joining'] is False
    assert {row['id'] for row in joiner.client.get(MINE).json() if row['can_change'] and not row['files']} == {row['id'] for row in missing}


def test_they_are_asked_every_day_until_the_documents_are_in(hr, begin, monkeypatch):  # noqa: F811
    started, joiner, missing = owing(hr, begin)
    page = hr[1].get(f"{HR}{started['id']}/").json()
    send(hr[1], 'post', f"{HR}{started['id']}/check/", {'answer_ids': [r['id'] for r in page['answers'] if r['files'] or r['value']], 'state': 'ok'})
    assert send(hr[1], 'post', f"{HR}{started['id']}/verify/").status_code == 200
    first, second = (row['label'] for row in missing)

    def on(days):
        monkeypatch.setattr(upkeep, 'today', lambda: today() + timedelta(days=days))
        return upkeep.remind_documents()
    asked = f'Please upload these 2 documents: {first}, {second}'
    assert told(joiner.id).count(asked) == 1  # The moment HR verified them.
    assert (on(0), on(1), on(1)) == (0, 1, 0)
    assert told(joiner.id).count(asked) == 2
    assert upload(joiner, missing[0]).status_code == 200
    assert on(2) == 1 and told(joiner.id)[-1] == f'Please upload this document: {second}'
    assert upload(joiner, missing[1]).status_code == 200
    assert on(3) == 0


def test_the_daily_email_goes_to_the_company_address_while_documents_are_missing(live, hr, begin, mailoutbox, settings):  # noqa: F811
    started, joiner, missing = owing(hr, begin, missing=1)
    page = hr[1].get(f"{HR}{started['id']}/").json()
    send(hr[1], 'post', f"{HR}{started['id']}/check/", {'answer_ids': [r['id'] for r in page['answers'] if r['files'] or r['value']], 'state': 'ok'})
    assert send(hr[1], 'post', f"{HR}{started['id']}/verify/").status_code == 200
    assert upkeep.remind_documents() == 0  # Asked today already.
    sent = mail('documents', mailoutbox, settings)
    assert sent.to == ['ananya.rao@example.test'] and sent.subject == 'Your documents are still pending'
    assert missing[0]['label'] in sent.body and '/settings/documents' in sent.alternatives[0][0]


# ---------- wording ----------
def test_hr_changes_the_wording_and_can_switch_all_but_the_first_off(live, staff, begin, mailoutbox, settings, hr):
    editor = staff(role='super_admin')[1]
    page = {'subject': 'Hello {{recipient_name}}', 'html': '<p>Welcome aboard. <a href="{{sign_in_link}}">Start</a></p>', 'is_active': True}
    assert send(editor, 'put', EMAILS + 'onboarding_form/', page).status_code == 200
    begin()
    create_due()
    letter = mail('form', mailoutbox, settings)
    assert letter.subject == 'Hello Ananya' and 'Welcome aboard' in letter.body and '/welcome#' in letter.body

    assert send(editor, 'put', EMAILS + 'onboarding_form/', {**page, 'html': '<p>Hi</p>'}).status_code == 400
    assert send(editor, 'put', EMAILS + 'onboarding_form/', {**page, 'is_active': False}).status_code == 400
    ready = {'subject': 'Done', 'html': '<p>Done</p>', 'is_active': False}
    assert send(editor, 'put', EMAILS + 'onboarding_ready/', ready).status_code == 200
    started = fetch_one('SELECT id FROM onboardings')['id']
    joiner = Joiner(started)
    joiner.fill()
    joiner.submit()
    assert verify(hr[1], started).status_code == 200
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE data->>'email'='ready'")['n'] == 0


def test_a_switched_off_email_is_not_promised_in_practice(staff, begin, hr):
    editor = staff(role='super_admin')[1]
    send(editor, 'put', EMAILS + 'onboarding_ready/', {'subject': 'Done', 'html': '<p>Done</p>', 'is_active': False})
    joiner = Joiner(begin()[1]['joiner']['id'])
    joiner.fill()
    joiner.submit()
    would = verify(hr[1], fetch_one('SELECT id FROM onboardings')['id']).json()['would']
    assert would[-1]['title'] == 'No email, because it is switched off'


def test_the_emails_are_hidden_while_onboarding_is_off(staff, settings):
    editor = staff(role='super_admin')[1]
    assert sum(row['key'].startswith('onboarding_') for row in editor.get(EMAILS).json()) == 5
    settings.ONBOARDING_MODE = 'off'
    assert not any(row['key'].startswith('onboarding_') for row in editor.get(EMAILS).json())


def test_verifying_without_documents_works_for_the_website_role(become, hr, begin):  # noqa: F811
    started, joiner, missing = owing(hr, begin)
    page = hr[1].get(f"{HR}{started['id']}/").json()
    become('pravi_app')
    checked = [r['id'] for r in page['answers'] if r['files'] or r['value']]
    assert send(hr[1], 'post', f"{HR}{started['id']}/check/", {'answer_ids': checked, 'state': 'ok'}).status_code == 200
    assert send(hr[1], 'post', f"{HR}{started['id']}/verify/").status_code == 200
    execute('RESET ROLE')
    assert len([title for title in told(joiner.id) if title.startswith('Please upload')]) == 1
