"""Choose who decides a leave request."""
from datetime import date, datetime
from uuid import UUID

from ninja.errors import HttpError

from apps.hrms.queries import employees as employee_queries
from apps.hrms.services.leave_rules import UTC


def resolve_approver(
    employee: dict,
    *,
    today: date,
) -> tuple[UUID, datetime | None]:
    """Determine assigned approver and whether the request escalates immediately."""
    employee_id: UUID = employee["id"]
    manager_id: UUID | None = employee["manager_id"]

    if manager_id is not None and manager_id != employee_id:
        away = employee_queries.is_manager_away_on_date(manager_id, today)
        escalated_at = datetime.now(tz=UTC) if away else None
        return manager_id, escalated_at

    # Nobody stands above a super admin, so another super admin decides. If there is none, HR does.
    above = employee_queries.find_other_super_admin(employee_id) \
        or employee_queries.get_department_head_for_employee(employee_id)
    if above is not None:
        away = employee_queries.is_manager_away_on_date(above["id"], today)
        return above["id"], datetime.now(tz=UTC) if away else None

    fallback = employee_queries.find_fallback_leave_manager(employee_id)
    if fallback is not None:
        return fallback["id"], datetime.now(tz=UTC)

    raise HttpError(422, "Nobody can decide your leave yet. A super admin has to give someone else the access to approve leave requests")
