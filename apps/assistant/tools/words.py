"""How the assistant writes dates and steps, and the addresses it links to."""
import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo

LOCAL = ZoneInfo('Asia/Kolkata')
STEPS = {
    'applied': 'Applied', 'shortlist_pending': 'Under Review', 'shortlisted': 'Shortlisted', 'screening_pending': 'Awaiting Screening',
    'screened': 'Screening Completed', 'approval_pending': 'Awaiting Approval', 'schedule_pending': 'Awaiting Scheduling',
    'scheduled': 'Interview Scheduled', 'conducted': 'Awaiting Confirmation', 'feedback_pending': 'Awaiting Feedback',
    'feedback_submitted': 'Feedback Submitted', 'call_pending': 'Awaiting Offer Call', 'called': 'Offer Call Completed',
    'offer_sent': 'Offer Sent', 'on_hold': 'On Hold', 'accepted': 'Offer Accepted', 'offer_rejected': 'Offer Declined',
    'did_not_join': 'No-Show', 'rejected': 'Rejected', 'withdrawn': 'Withdrawn',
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
    return f"Round {row['round']}: {name}" if row.get('round') and row['step'] in IN_ROUND else name


def candidate_href(application_id):
    return f'/recruitment/applications/{application_id}'


def job_href(job_id):
    return f'/recruitment/jobs/{job_id}'


def request_href(request_id, own=True):
    """One's own leave is under My leave, that of the people one manages or decides for under My team."""
    return f'/leave/requests/{request_id}' if own else f'{APPROVALS}/{request_id}'


def working_days(first, count, closed=(), off=lambda day: day.weekday() >= 5):
    """The next days from first on that are not a weekend or in closed."""
    found = []
    while len(found) < count:
        if not off(first) and first not in closed:
            found.append(first)
        first += timedelta(days=1)
    return found


MONTHS = ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec')
WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


def said_day(text, today):
    """A day as people or an AI write it, as 2027-02-22. What is not clear stays as it is, and the card asks."""
    said = ' '.join(re.sub(r'(?<=\d)(st|nd|rd|th)\b|,|\bof\b|\bthe\b|\bon\b', ' ', text.casefold()).split())
    if said in ('today', 'tomorrow', 'day after tomorrow'):
        return (today + timedelta(days=('today', 'tomorrow', 'day after tomorrow').index(said))).isoformat()
    if re.fullmatch(r'(this |coming )?(mon|tues?|wed(nes)?|thu(rs)?|fri|sat(ur)?|sun)(day)?', said):  # "Next Monday" can mean two days.
        ahead = (WEEKDAYS.index(said.split()[-1][:3]) - today.weekday()) % 7
        return (today + timedelta(days=ahead)).isoformat()
    month = r'(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?'
    weekday = r'(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]* )?'
    found = (re.fullmatch(rf'{weekday}(?P<day>\d{{1,2}})[ -]?{month}[ -]?(?P<year>\d{{4}})?', said)
             or re.fullmatch(rf'{weekday}{month} ?(?P<day>\d{{1,2}})(?: (?P<year>\d{{4}}))?', said)
             or re.fullmatch(r'(?P<day>\d{1,2})[/.-](?P<month>\d{1,2})[/.-](?P<year>\d{4})', said))  # The day is first in India.
    if not found:
        return text
    number = found['month']
    number = int(number) if number.isdigit() else MONTHS.index(number) + 1
    try:
        chosen = date(int(found['year'] or today.year), number, int(found['day']))
        if not found['year'] and chosen < today - timedelta(days=60):  # In December, "5 January" is next year.
            chosen = chosen.replace(year=today.year + 1)
    except ValueError:
        return text
    return chosen.isoformat()


def said_time(text):
    """A time as 15:00. "3" alone stays unclear: it can be morning or afternoon."""
    found = re.fullmatch(r'(\d{1,2})(?:[:.](\d{2}))? ?([ap])\.?m\.?', text.strip().casefold())
    if not found or not 1 <= int(found[1]) <= 12:
        return text
    return f"{int(found[1]) % 12 + (12 if found[3] == 'p' else 0):02d}:{found[2] or '00'}"
