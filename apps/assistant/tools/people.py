"""Work details of colleagues, as on the People page. Never contact or personal details."""
from ninja import Schema
from ninja.errors import HttpError
from pydantic import Field

from apps.common import permissions as P
from apps.assistant.tools.registry import Result, tool, with_any
from apps.common.authorization import has_permission
from apps.people.queries import employees
from apps.people.services.common import today

FEW = 15

PEOPLE_PAGES = with_any(P.PEOPLE_READ, P.DEPARTMENTS_READ, P.ONBOARDING_READ)  # Everyone else is sent away from them.


class Search(Schema):
    text: str = Field('', max_length=100, description='Part of a name, job title, team or department. Empty for everyone.')


def named(rows, text, key='name'):
    """Rows whose name fits. A name that fits completely wins, so "Asha Rao" is not also "Asha Rao Patel"."""
    words = text.casefold().split()
    fitting = [row for row in rows if all(word in row[key].casefold() for word in words)]
    exact = [row for row in fitting if row[key].casefold() == ' '.join(words)]
    return exact or fitting


def one_person(name):
    found = named(employees.colleagues(today()), name)
    if len(found) == 1:
        return found[0]
    if not found:
        raise HttpError(400, 'Nobody who works here has this name')
    raise HttpError(400, 'Several people have this name, ask which one: ' + ', '.join(f"{row['name']} ({row['job_title']})" for row in found[:FEW]))


@tool('Finds colleagues: job title, team, department and manager. Without an address or phone number.', step='Looking up people', params=Search)
def find_people(actor, params):
    everyone = employees.colleagues(today())
    names = {row['id']: row['name'] for row in everyone}
    words = params.text.casefold().split()
    found = [row for row in everyone if all(word in ' '.join(filter(None, (
        row['name'], row['job_title'], row['team_name'], row['department_name']))).casefold() for word in words)]
    return Result({'total': len(found), 'people': [
        {'name': row['name'], 'job_title': row['job_title'], 'team': row['team_name'], 'department': row['department_name'],
         'manager': names.get(row['manager_id']), 'is_this_person': row['user_id'] == actor.id,
         'reports': [person['name'] for person in everyone if person['manager_id'] == row['id']][:FEW]} for row in found[:FEW]]},
        # The page of one person is only for people who manage records.
        sources=[{'label': row['name'], 'href': f"/people/{row['id']}"} for row in found[:3]] if has_permission(actor, P.PEOPLE_READ)
        else [{'label': 'Teams', 'href': '/people/teams'}] if PEOPLE_PAGES(actor) else [])
