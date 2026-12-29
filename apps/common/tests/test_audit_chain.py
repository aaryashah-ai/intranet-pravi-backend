from uuid import uuid4

import pytest
from django.core.management import CommandError, call_command

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.services.audit import chain_head, record_event

pytestmark = pytest.mark.django_db


def record(count=1):
    for number in range(count):
        record_event(actor_id=None, action='test.event', entity='tests', entity_id=uuid4(),
                     old_value={}, new_value={'z': number, 'a': 'é', 'nested': {'b': 1.5, 'a': [None, True]}})


def tamper(statement, params=()):
    # Only a table owner can do this. The runtime roles cannot (test_database_roles.py).
    execute('ALTER TABLE audit_events DISABLE TRIGGER USER')
    execute(statement, params)
    execute('ALTER TABLE audit_events ENABLE TRIGGER USER')


def verify(capsys, **options):
    call_command('verify_audit_chain', **options)
    return capsys.readouterr().out.strip().rsplit(' ', 1)[-1]


def test_chain_verifies_and_returns_its_head(capsys):
    call_command('verify_audit_chain')
    record(3)
    head = verify(capsys)
    assert head == f"3:{chain_head()['event_hash']}"
    record()
    assert verify(capsys, expect=head).startswith('4:')


@pytest.mark.parametrize('statement,message', [
    ("UPDATE audit_events SET new_value='{}' WHERE chain_seq=2", 'event 2 .* was changed'),
    ("UPDATE audit_events SET at=at+interval '1 second' WHERE chain_seq=2", 'event 2 .* was changed'),
    ('DELETE FROM audit_events WHERE chain_seq=2', 'event 2 is missing'),
    ("INSERT INTO audit_events (action,entity,entity_id) VALUES ('forged','tests','1')", 'outside the chain'),
])
def test_changes_are_detected(statement, message):
    record(3)
    tamper(statement)
    with pytest.raises(CommandError, match=message):
        call_command('verify_audit_chain')


def test_deleted_newest_event_needs_the_saved_head(capsys):
    record(3)
    head = verify(capsys)
    tamper('DELETE FROM audit_events WHERE chain_seq=3')
    call_command('verify_audit_chain')
    with pytest.raises(CommandError, match='Events after 2 are missing'):
        call_command('verify_audit_chain', expect=head)
    record()
    with pytest.raises(CommandError, match='differs from the saved head'):
        call_command('verify_audit_chain', expect=head)
    with pytest.raises(CommandError, match='must look like'):
        call_command('verify_audit_chain', expect='wrong')


def test_events_from_before_chaining_are_covered(capsys):
    for number in range(2):
        execute("INSERT INTO audit_events (action,entity,entity_id,new_value) VALUES ('old','tests',%s,'{\"b\":1,\"a\":2}')", (str(number),))
    record()
    assert [row['action'] for row in fetch_all('SELECT action FROM audit_events WHERE chain_seq>0 ORDER BY chain_seq')] \
        == ['audit.chain_started', 'test.event']
    assert verify(capsys).startswith('2:')
    tamper("UPDATE audit_events SET entity_id='changed' WHERE action='old' AND entity_id='1'")
    with pytest.raises(CommandError, match='before chaining'):
        call_command('verify_audit_chain')


def test_key_rotation_keeps_old_events_verifiable(settings, capsys):
    record()
    old = settings.AUDIT_HMAC_KEYS
    new = 'v2:' + 'Y2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2M='
    settings.AUDIT_HMAC_KEYS = f'{new},{old}'
    record()
    assert verify(capsys).startswith('2:')
    assert fetch_one('SELECT hash_key_version FROM audit_events WHERE chain_seq=2')['hash_key_version'] == 'v2'
    settings.AUDIT_HMAC_KEYS = new
    with pytest.raises(CommandError, match='needs key v1'):
        call_command('verify_audit_chain')
