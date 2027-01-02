"""Who sees whose leave, and leave numbers: company values that each team can replace."""
from datetime import timedelta
from decimal import Decimal

from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import has_permission
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.hrms.queries.employees import get_employee_by_user_id
from apps.hrms.queries.ledger import is_period_credited
from apps.hrms.services.leave_rules import (
    CREDIT_MONTHS, credit_rule, next_credit_day, next_schedule_start, period_bounds, period_for_date, today_ist,
)
from apps.people.queries import organization, team_settings as queries
from .common import found, nonnull, write_transaction


def require_super_admin(actor):
    # Read again under the write lock, so a role removed a moment ago no longer counts.
    if current_actor(actor).role != "super_admin":
        raise HttpError(403, "Only a super admin can change these settings")


# The most days for each month that a credit covers. Credits cannot be deleted if a number was a typing mistake.
MOST_DAYS_A_MONTH = 10


def plain(value):
    """A value as the audit log keeps it."""
    if isinstance(value, Decimal):
        return float(value)
    return value if value is None or isinstance(value, (int, float, str)) else str(value)


def record_change(actor, *, entity, entity_id, old, new):
    changed = [field for field in new if field != "id" and old[field] != new[field]]
    record_event(actor_id=actor.id, action=f"{entity}.updated", entity=entity, entity_id=entity_id,
                 old_value={field: plain(old[field]) for field in changed},
                 new_value={field: plain(new[field]) for field in changed})


def check_days(days, every):
    most = MOST_DAYS_A_MONTH * CREDIT_MONTHS[every]
    if days > most:
        raise HttpError(400, f"Choose at most {most} days")


def company_view(company=None):
    return policy_view(company or queries.get_company())


def policy_view(company):
    """The leave policy of the company or of a leave type: the schedule chosen last, and the one in use until that starts."""
    today = today_ist()
    now = credit_rule(company, today)
    waiting = company["leave_next_from"] and company["leave_next_from"] > today
    return {**company,
            "leave_days": company["leave_next_days"] if waiting else now.days,
            "leave_every": company["leave_next_every"] if waiting else now.every,
            "leave_now": {"days": now.days, "every": now.every,
                          "until": company["leave_next_from"] - timedelta(days=1)} if waiting else None,
            "leave_next_credit": None if company.get("on_date") or company.get("per_occasion") else _next_credit(company, today),
            "other_way_until": company["starts_on"] - timedelta(days=1)
            if company.get("special") and company["starts_on"] > today else None}


def _next_credit(policy, today):
    """The next day on which people get days, also when this period was already credited before its day."""
    # Only a leave type has a first day.
    type_id = policy["id"] if "starts_on" in policy else None
    day = next_credit_day(policy, max(today, policy.get("starts_on", today)))
    period = period_for_date(credit_rule(policy, day).every, day)
    if is_period_credited(period, leave_type_id=type_id):
        return next_credit_day(policy, period_bounds(period)[1] + timedelta(days=1))
    return day


def schedule_changes(company, changes, *, teams_follow=True):
    """The columns for a new number or schedule. A new schedule starts when the period already credited is over."""
    today = today_ist()
    now, chosen = credit_rule(company, today), policy_view(company)
    days, every = changes.get("leave_days", chosen["leave_days"]), changes.get("leave_every", chosen["leave_every"])
    check_days(days, every)
    none = {"leave_next_days": None, "leave_next_every": None, "leave_next_from": None}
    if every == now.every:
        return {"leave_days": days, "leave_every": every, **none}
    if teams_follow and every != chosen["leave_every"] and (teams := queries.list_teams_with_own_days()):
        raise HttpError(409, f"These teams have their own number of leave days: {', '.join(teams)}. Remove those first")
    return {"leave_days": now.days, "leave_every": now.every, "leave_next_days": days, "leave_next_every": every,
            "leave_next_from": next_schedule_start(now.every, every, today)}


@write_transaction
def patch_company(actor, changes):
    require_super_admin(actor)
    return save_company(actor, changes)


@write_transaction
def patch_leave_numbers(actor, changes):
    """The leave policy. Who sees whose leave, and the numbers of one team, stay with super admins."""
    now = current_actor(actor)
    if now.role != "super_admin" and not has_permission(now, P.POLICY_UPDATE):
        raise HttpError(403, "Permission denied")
    return save_company(actor, changes)


def save_company(actor, changes):
    # Without a carry limit every unused day is carried over.
    nonnull(changes, [field for field in queries.COMPANY_FIELDS if field != "leave_carry_limit"])
    old = queries.get_company()
    if "saturdays_off" in changes:
        changes = {**changes, "saturdays_off": sorted(set(changes["saturdays_off"]))}
        # The working week changes how every day of leave is counted.
        if changes["saturdays_off"] != old["saturdays_off"]:
            require_super_admin(actor)
    new = {**old, **changes}
    if "leave_days" in changes or "leave_every" in changes:
        new.update(schedule_changes(old, changes))
    if new != old:
        queries.save_company(new, actor.id)
        record_change(actor, entity="settings", entity_id=old["id"], old=old, new=new)
    return company_view(new)


def team_view(team):
    own, company = queries.get_team(team["id"]), queries.get_company()
    company["leave_days"] = credit_rule(company, today_ist()).days
    return {"team_id": team["id"], "team_name": team["name"], **{field: {
        "value": company[field] if own[field] is None else own[field],
        "source": "company" if own[field] is None else "team",
        "company_value": company[field],
    } for field in queries.FIELDS}}


def for_team(actor, team_id):
    team = found(organization.get_team(team_id), "Team")
    if actor.role != "super_admin" and not any(
            has_permission(actor, key) for key in (P.POLICY_UPDATE, P.DEPARTMENTS_READ)):
        employee = get_employee_by_user_id(actor.id)
        if employee is None or (employee["team_id"] != team_id and employee["id"] != team["manager_id"]):
            raise HttpError(403, "Permission denied")
    return team_view(team)


@write_transaction
def patch_team(actor, team_id, changes):
    require_super_admin(actor)
    team = found(organization.get_team(team_id), "Team")
    old = queries.get_team(team_id)
    new = {**old, **changes}
    if changes.get("leave_days") is not None:
        company = company_view()
        if company["leave_now"]:
            raise HttpError(409, "Leave is about to be given on another schedule. Set this after it starts")
        check_days(changes["leave_days"], company["leave_every"])
    if new != old:
        queries.save_team(team_id, new, actor.id)
        record_change(actor, entity="team_settings", entity_id=team_id, old=old, new=new)
    return team_view(team)
