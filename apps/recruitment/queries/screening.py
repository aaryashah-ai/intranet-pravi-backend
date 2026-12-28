from apps.common.db.queries import fetch_all, fetch_one
from apps.recruitment.queries.applications import application_scope

FIELDS = ('outcome', 'callback_at', 'experience_years', 'current_pay', 'expected_pay', 'notice_period_days',
          'can_join_from', 'city', 'willing_to_relocate', 'work_mode', 'other_offers', 'reason_for_moving',
          'recommendation', 'notes')


def insert(application_id, actor_id, values):
    return fetch_one('INSERT INTO screening_calls (application_id,called_by,called_at,' + ','.join(FIELDS)
                     + ') VALUES (%s,%s,clock_timestamp(),' + ','.join(['%s'] * len(FIELDS)) + ') RETURNING id',
                     (application_id, actor_id, *(values[key] for key in FIELDS)))['id']


def get(call_id):
    return fetch_one('SELECT * FROM screening_calls WHERE id=%s', (call_id,))


def history(application_id, limit, offset):
    total = fetch_one('SELECT COUNT(*) AS n FROM screening_calls WHERE application_id=%s', (application_id,))['n']
    items = fetch_all('SELECT * FROM screening_calls WHERE application_id=%s ORDER BY called_at DESC,id DESC LIMIT %s OFFSET %s',
                     (application_id, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def callbacks(actor, through, limit, offset):
    scope, params = application_scope(actor)
    query = """SELECT latest.* FROM applications a JOIN LATERAL (
        SELECT sc.* FROM screening_calls sc WHERE sc.application_id=a.id ORDER BY called_at DESC,id DESC LIMIT 1
        ) latest ON TRUE WHERE a.stage='shortlisted' AND latest.outcome='call_back'
        AND latest.callback_at<=%s AND (""" + scope + ')'
    params = (through, *params)
    total = fetch_one('SELECT COUNT(*) AS n FROM (' + query + ') matching', params)['n']
    items = fetch_all(query + ' ORDER BY latest.callback_at,latest.id LIMIT %s OFFSET %s', (*params, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)
