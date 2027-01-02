from uuid import uuid4
import io
import json
import pytest
from django.core import mail
from django.core.management import call_command
from apps.common.db.queries import execute, fetch_all, fetch_one
from .test_reviews import move, post, patch

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


@pytest.fixture
def template(admin):
    response = admin[1].post(BASE + 'email-templates/', {'key':'candidate_rejection','name':'Synthetic template',
        'subject':'Update on {{job_title}}','body':'Hello {{ candidate_name }}, this is synthetic test copy.'}, content_type='application/json')
    assert response.status_code == 201, response.content
    return response.json()


def test_manual_rejection_queue_snapshots_and_deduplication(template, submit, admin, staff):
    job, application = submit()
    hr, client = staff(role='hr')
    path = f"applications/{application['id']}/rejection-email/"
    payload = {'request_id':str(uuid4()),'template_id':template['id']}
    assert post(client, path, payload).status_code == 409
    assert move(admin[1], application, 'applied', 'rejected', reason='Synthetic decision').status_code == 200
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox')['n'] == 0
    result = post(client, path, payload)
    assert result.status_code == 202 and result.json()['status'] == 'queued'
    assert result.json()['body'] == 'Hello Synthetic Applicant, this is synthetic test copy.'
    assert result.json()['created_by'] == str(hr.id)
    assert result.json()['attempts'] == 0 and result.json()['sent_at'] is None
    assert post(client, path, payload).json()['id'] == result.json()['id']
    assert post(client, path, {'template_id':template['id']}).json()['id'] == result.json()['id']
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox')['n'] == 1
    assert patch(admin[1], f"email-templates/{template['id']}/", {'body':'Changed {{candidate_name}}'}).status_code == 200
    history = client.get(BASE + f"applications/{application['id']}/emails/")
    assert history.status_code == 200 and history.json()['items'][0]['body'] == result.json()['body']
    assert 'Synthetic Applicant' not in json.dumps(fetch_all('SELECT new_value FROM audit_events'))


@pytest.mark.parametrize('values', [{'body':'{{Current Pay}}'}, {'subject':'{{9lives}}'},
    {'body':'{{ }}'}, {'body':'{% include "file" %}'}, {'body':'{{candidate_name'}, {'subject':'Bad\nHeader'}])
def test_template_placeholder_and_header_validation(template, admin, values):
    assert patch(admin[1], f"email-templates/{template['id']}/", values).status_code == 400


def test_template_permissions_retirement_and_validation(template, admin, staff, submit):
    _, hr = staff(role='employee', permissions={'candidates.manage'})
    _, none = staff(role='employee', permissions=set())
    assert hr.get(BASE + 'email-templates/').status_code == 200
    assert none.get(BASE + 'email-templates/').status_code == 403
    assert hr.post(BASE + 'email-templates/', {}, content_type='application/json').status_code in (403,422)
    assert patch(hr, f"email-templates/{template['id']}/", {'name':'Forbidden'}).status_code == 403
    assert patch(admin[1], f"email-templates/{template['id']}/", {'name':None}).status_code == 400
    assert patch(admin[1], f'email-templates/{uuid4()}/', {'name':'Missing'}).status_code == 404
    assert patch(admin[1], f"email-templates/{template['id']}/", {'is_active':False}).status_code == 200
    assert template['id'] not in [row['id'] for row in hr.get(BASE + 'email-templates/').json()]
    assert template['id'] in [row['id'] for row in admin[1].get(BASE + 'email-templates/').json()]
    _, application = submit()
    move(admin[1], application, 'applied', 'rejected')
    assert post(hr, f"applications/{application['id']}/rejection-email/", {'template_id':template['id']}).status_code == 400
    assert none.get(BASE + f"applications/{application['id']}/emails/").status_code == 403


def test_new_rejection_episode_allows_one_new_message(template, submit, admin):
    _, application = submit()
    send_path = f"applications/{application['id']}/rejection-email/"
    for number in range(2):
        assert move(admin[1], application, 'applied', 'rejected').status_code == 200
        assert post(admin[1], send_path, {'template_id':template['id']}).status_code == 202
        if number == 0:
            # Transaction timestamps can be out of insertion order; the event identity is authoritative.
            execute("UPDATE stage_events SET changed_at=now()+interval '1 day' WHERE application_id=%s AND to_stage='rejected'",(application['id'],))
            assert move(admin[1], application, 'rejected', 'back').status_code == 200
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox')['n'] == 2


def answers_go_to(settings):
    """Where the candidate's answer to each email goes, after really sending them."""
    settings.SMTP_HOST, settings.EMAIL_FROM = 'smtp.example.test', 'Pravi <intranet@example.test>'
    call_command('send_messages', stdout=io.StringIO())
    assert mail.outbox
    return {address for letter in mail.outbox for address in letter.reply_to or ['nobody']}


def shipped(client, key):
    return next(row for row in client.get(BASE + 'email-templates/').json() if row['key'] == key)


def test_shipped_templates_carry_the_approved_wording(staff):
    _, hr = staff(role='hr')
    rejection, on_hold = shipped(hr, 'candidate_rejection_next_round'), shipped(hr, 'candidate_on_hold_default')
    for row in (rejection, on_hold):
        assert row['updated_by'] is None
        assert row['body'].startswith('Dear Candidate,\n\nThank you for your interest in Pravi Research')
        assert row['body'].endswith('Regards,\nHR Team\nPravi Research')
    assert 'has not been shortlisted for the next round' in rejection['body']
    assert 'has currently been kept on hold' in on_hold['body']


def put_at(application, step):
    """Straight to a step, with its history: the way there is tested elsewhere."""
    execute('UPDATE applications SET step=%s,round=1,step_since=now() WHERE id=%s', (step, application['id']))
    execute('INSERT INTO stage_events (application_id,to_stage) VALUES (%s,%s)', (application['id'], step))


def test_on_hold_email_needs_the_step_and_an_on_hold_template(submit, admin, staff, settings):
    _, application = submit()
    sender, hr = staff(role='hr')
    _, none = staff(role='employee', permissions=set())
    path = f"applications/{application['id']}/on-hold-email/"
    on_hold = {'template_id': shipped(hr, 'candidate_on_hold_default')['id']}
    rejection = {'template_id': shipped(hr, 'candidate_rejection_next_round')['id']}
    assert post(hr, path, on_hold).status_code == 409
    put_at(application, 'on_hold')
    assert post(none, path, on_hold).status_code in (403, 404)
    assert post(hr, path, rejection).status_code == 400
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox')['n'] == 0  # Nothing is sent on its own.
    sent = post(hr, path, on_hold)
    assert (sent.status_code, sent.json()['kind'], sent.json()['status']) == (202, 'on_hold', 'queued')
    assert sent.json()['subject'].startswith('Update on your application for ') and '{{' not in sent.json()['subject'] + sent.json()['body']
    assert post(hr, path, on_hold).json()['id'] == sent.json()['id']  # Once each time somebody is put on hold.
    put_at(application, 'on_hold')
    assert post(hr, path, on_hold).json()['id'] != sent.json()['id']

    assert move(admin[1], application, 'on_hold', 'rejected', reason='Synthetic').status_code == 200
    rejected_path = f"applications/{application['id']}/rejection-email/"
    assert post(hr, rejected_path, on_hold).status_code == 400
    assert post(hr, rejected_path, rejection).json()['kind'] == 'rejection'
    items = hr.get(BASE + f"applications/{application['id']}/emails/").json()['items']
    assert sorted(item['kind'] for item in items) == ['on_hold', 'on_hold', 'rejection']
    assert answers_go_to(settings) == {sender.email}


def test_variables_are_filled_in_or_asked_for(template, submit, admin, staff):
    _, application = submit()
    hr, client = staff(role='hr')
    text = 'Dear {{first_name}} ({{candidate_name}}), {{job_title}} in {{ department }}, {{job_location}}. Come on **{{joining_date}}**. {{sender_name}}'
    assert patch(admin[1], f"email-templates/{template['id']}/", {'subject': '{{joining_date}}', 'body': text}).status_code == 200
    assert move(admin[1], application, 'applied', 'rejected').status_code == 200
    path = f"applications/{application['id']}/rejection-email/"

    def ask(**values):
        return post(client, path, {'template_id': template['id'], 'values': values})
    missing = ask()
    assert missing.status_code == 400 and missing.json()['detail'] == 'Fill in: joining date'
    # A secret is never looked up because someone wrote its name, and automatic ones cannot be changed.
    assert ask(joining_date='4 January', candidate_name='Someone else').status_code == 400
    assert ask(joining_date='').status_code == 422 and ask(joining_date='a\nBcc: x').status_code == 422
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox')['n'] == 0
    sent = ask(joining_date='4 *January*').json()
    row = fetch_one("""SELECT c.full_name,j.title,j.location,d.name FROM applications a JOIN candidates c ON c.id=a.candidate_id
        JOIN jobs j ON j.id=a.job_id JOIN departments d ON d.id=j.department_id WHERE a.id=%s""", (application['id'],))
    sender = fetch_one('SELECT name FROM users WHERE id=%s', (hr.id,))['name']
    assert sent['subject'] == '4 *January*'
    assert sent['body'] == (f"Dear {row['full_name'].split()[0]} ({row['full_name']}), {row['title']} in {row['name']}, {row['location']}. "
                            f"Come on **4 \\*January\\***. {sender}")


def test_a_name_that_looks_private_only_asks_for_a_value(template, submit, admin):
    _, application = submit()
    assert patch(admin[1], f"email-templates/{template['id']}/", {'body': '{{current_pay}} {{resume_text}}'}).status_code == 200
    assert move(admin[1], application, 'applied', 'rejected').status_code == 200
    answer = post(admin[1], f"applications/{application['id']}/rejection-email/", {'template_id': template['id']})
    assert answer.status_code == 400 and answer.json()['detail'] == 'Fill in: current pay, resume text'
