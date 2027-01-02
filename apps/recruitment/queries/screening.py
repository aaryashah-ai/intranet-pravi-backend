from uuid import uuid4

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import SCREENING_CALLS
from apps.recruitment.queries.applications import application_scope

FIELDS = ('outcome', 'callback_at', 'experience_years', 'current_pay', 'current_pay_variable',
          'expected_pay', 'expected_pay_variable', 'notice_period_days', 'can_join_from', 'city', 'willing_to_relocate', 'work_mode', 'other_offers', 'reason_for_moving',
          'recommendation', 'notes')


def insert(application_id, actor_id, values):
    call_id = uuid4()
    row = {**{key: values[key] for key in FIELDS if key not in SCREENING_CALLS.columns},
           **SCREENING_CALLS.seal(call_id, values), 'id': call_id, 'application_id': application_id, 'called_by': actor_id}
    execute(f"INSERT INTO screening_calls ({','.join(row)},called_at) VALUES ({','.join(['%s'] * len(row))},clock_timestamp())",
            tuple(row.values()))
    return call_id


def get(call_id):
    return SCREENING_CALLS.open(fetch_one('SELECT * FROM screening_calls WHERE id=%s', (call_id,)))


def history(application_id, limit, offset):
    total = fetch_one('SELECT COUNT(*) AS n FROM screening_calls WHERE application_id=%s', (application_id,))['n']
    items = fetch_all('SELECT * FROM screening_calls WHERE application_id=%s ORDER BY called_at DESC,id DESC LIMIT %s OFFSET %s',
                     (application_id, limit, offset))
    return dict(items=[SCREENING_CALLS.open(item) for item in items], total=total, limit=limit, offset=offset)


# Lists show what people at these steps expect.
WITH_PAY = ('screened', 'approval_pending', 'call_pending', 'called', 'offer_sent')


def latest(actor, limit, offset):
    """Expected pay and notice period from the last call with each candidate whose row shows them."""
    scope, params = application_scope(actor)
    rows = """ FROM applications a JOIN LATERAL (SELECT sc.id,sc.application_id,sc.expected_pay,sc.expected_pay_enc,sc.notice_period_days
        FROM screening_calls sc WHERE sc.application_id=a.id ORDER BY called_at DESC,id DESC LIMIT 1) latest ON TRUE
        WHERE a.step=ANY(%s) AND (""" + scope + ')'
    params = (list(WITH_PAY), *params)
    total = fetch_one('SELECT COUNT(*) AS n' + rows, params)['n']
    items = fetch_all('SELECT latest.*' + rows + ' ORDER BY latest.application_id LIMIT %s OFFSET %s', (*params, limit, offset))
    for item in items:
        # The other details of the call stay encrypted in the database.
        item.update({f'{column}_enc': None for column in SCREENING_CALLS.columns if f'{column}_enc' not in item})
    return dict(items=[SCREENING_CALLS.open(item) for item in items], total=total, limit=limit, offset=offset)


def count_to_call(actor):
    # A requested call back is counted by callbacks() instead, once it is due.
    scope, params = application_scope(actor)
    return fetch_one("""SELECT COUNT(*) AS n FROM applications a LEFT JOIN LATERAL (
        SELECT sc.outcome FROM screening_calls sc WHERE sc.application_id=a.id ORDER BY called_at DESC,id DESC LIMIT 1
        ) latest ON TRUE WHERE a.step='screening_pending' AND latest.outcome IS DISTINCT FROM 'call_back'
        AND (""" + scope + ')', params)['n']


def callbacks(actor, through, limit, offset):
    scope, params = application_scope(actor)
    query = """SELECT latest.* FROM applications a JOIN LATERAL (
        SELECT sc.* FROM screening_calls sc WHERE sc.application_id=a.id ORDER BY called_at DESC,id DESC LIMIT 1
        ) latest ON TRUE WHERE a.step='screening_pending' AND latest.outcome='call_back'
        AND latest.callback_at<=%s AND (""" + scope + ')'
    params = (through, *params)
    total = fetch_one('SELECT COUNT(*) AS n FROM (' + query + ') matching', params)['n']
    items = fetch_all(query + ' ORDER BY latest.callback_at,latest.id LIMIT %s OFFSET %s', (*params, limit, offset))
    return dict(items=[SCREENING_CALLS.open(item) for item in items], total=total, limit=limit, offset=offset)
