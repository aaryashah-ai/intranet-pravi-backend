"""Interview times that are free for everybody on the panel."""
from datetime import datetime, time, timedelta

from django.utils import timezone

from apps.assistant.queries.hiring import busy
from apps.assistant.tools.words import LOCAL
from apps.hrms.services.calendar import get_calendar_feed

OPEN, CLOSE, STEP = time(10), time(18, 30), timedelta(minutes=30)


def span(day, at, minutes):
    start = datetime.combine(day, at, LOCAL)
    return start, start + timedelta(minutes=minutes)


def free_times(day, minutes, employee_ids, exclude=None):
    taken = busy(employee_ids, *span(day, time.min, 24 * 60), exclude)
    start, end = span(day, OPEN, minutes)
    closing, found = datetime.combine(day, CLOSE, LOCAL), []
    while end <= closing:
        if start > timezone.now() and not any(row['starts_at'] < end and row['ends_at'] > start for row in taken):
            found.append(start.time())
        start, end = start + STEP, end + STEP
    return found


def on_leave(actor, employee_ids, first, last):
    """Name and days of panel members who are away then, only as far as this person may see it in the leave calendar."""
    feed = get_calendar_feed(actor, from_day=first, to_day=last)
    away = [(row['employee_id'], row['employee_name'], row['from_day'], row['to_day']) for row in feed['leaves'] if row['status'] == 'approved']
    away += [(row['employee_id'], row['employee_name'], row['day'], row['day']) for row in feed['birthdays']]
    return [(name, start, end) for employee_id, name, start, end in away if str(employee_id) in set(map(str, employee_ids))]
