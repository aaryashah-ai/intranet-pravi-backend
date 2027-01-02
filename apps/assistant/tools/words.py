"""How the assistant writes dates and steps, and the addresses it links to."""
from datetime import timedelta
from zoneinfo import ZoneInfo

LOCAL = ZoneInfo('Asia/Kolkata')
STEPS = {
    'applied': 'Applied', 'shortlist_pending': 'In review', 'shortlisted': 'Shortlisted', 'screening_pending': 'Pending screening',
    'screened': 'Screened', 'approval_pending': 'Pending approval', 'schedule_pending': 'Pending scheduling',
    'scheduled': 'Interview scheduled', 'conducted': 'Interview held', 'feedback_pending': 'Feedback pending',
    'feedback_submitted': 'Feedback submitted', 'call_pending': 'Offer call to make', 'called': 'Offer call done',
    'offer_sent': 'Offer rolled out', 'on_hold': 'On hold', 'accepted': 'Offer accepted', 'offer_rejected': 'Offer rejected',
    'did_not_join': 'Did not join after acceptance', 'rejected': 'Rejected', 'withdrawn': 'Withdrawn',
}
IN_ROUND = ('schedule_pending', 'scheduled', 'conducted', 'feedback_pending', 'feedback_submitted')
MY_LEAVE, APPROVALS, ATS, JOINERS = '/leave/overview', '/leave/approvals', '/recruitment', '/people/joiners'


def local(moment):
    return moment.astimezone(LOCAL)


def day(value):
    return f'{value:%a} {value.day} {value:%b %Y}'


def days(first, last):
    return day(first) if first == last else f'{day(first)} to {day(last)}'


def clock(value):
    return f'{value.hour % 12 or 12}:{value:%M} {"am" if value.hour < 12 else "pm"}'


def moment(value):
    value = local(value)
    return f'{day(value)}, {clock(value)}'


def short(value, with_time=False):
    """For the lines of a card: 4 Dec, or 4 Dec, 3:00 pm."""
    value = local(value)
    return f'{value.day} {value:%b}' + (f', {clock(value)}' if with_time else '')


def number(value):
    """2.00 is 2, and 0.50 is 0.5."""
    return f'{value.normalize():f}'


def amount(value):
    return f'{number(value)} day{"" if value == 1 else "s"}'


def step(row):
    name = STEPS.get(row['step'], row['step'])
    return f"{name}, round {row['round']}" if row.get('round') and row['step'] in IN_ROUND else name


def candidate_href(application_id):
    return f'/recruitment/applications/{application_id}'


def job_href(job_id):
    return f'/recruitment/jobs/{job_id}'


def request_href(request_id):
    return f'/leave/requests/{request_id}'


def working_days(first, count, closed=()):
    """The next days from first on that are not a weekend or in closed."""
    found = []
    while len(found) < count:
        if first.weekday() < 5 and first not in closed:
            found.append(first)
        first += timedelta(days=1)
    return found
