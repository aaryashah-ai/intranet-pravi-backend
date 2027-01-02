from django.http import HttpResponse
from ninja import Query, Router
from uuid import UUID

from apps.onboarding.configuration import is_on as onboarding_on
from apps.common.authentication import AnySessionAuth, AuthenticatedUser

from .schemas import (
    CurrentUserOut, HealthOut, NotificationOut, NotificationReadOut, NotificationsReadIn, NotificationsReadOut, PendingWorkOut,
)
from apps.common.db.rls import with_rls
from apps.common.queries import messaging
from apps.people.api.schemas import Page
from apps.people.services.company_email import company_domain
from apps.people.services.common import found
from apps.recruitment.services import pending

router = Router(tags=["system"])


@router.get("/health/", response=HealthOut, auth=None)
def health(request):
    return {"status": "ok", "service": "pravi-intranet-api"}


@router.get("/me/", response=CurrentUserOut, auth=AnySessionAuth())
def current_user(request, response: HttpResponse):
    response["Cache-Control"] = "private, no-store"
    user: AuthenticatedUser = request.auth
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "is_joining": user.joining_id is not None,
        "company_domain": company_domain(),
        # Nobody sees the menu entry of something that is switched off.
        "permissions": sorted(user.permissions - (frozenset() if onboarding_on() else {key for key in user.permissions
                                             if key.startswith(("onboarding", "joiner_verification"))})),
    }


@router.get('/pending-work/', response=PendingWorkOut)
def pending_work(request):
    return pending.counts(request.auth)


@router.get('/notifications/', response=Page[NotificationOut])
@with_rls
def notifications(request, unread: bool = False, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return messaging.inbox(request.auth.id, unread, limit, offset)


@router.post('/notifications/read-all/', response=NotificationsReadOut)
@with_rls
def read_all_notifications(request, payload: NotificationsReadIn):
    return found(messaging.mark_all_read(request.auth.id, payload.newest_id), 'Notification')


@router.post('/notifications/{notification_id}/read/', response=NotificationReadOut)
@with_rls
def read_notification(request, notification_id: UUID):
    return found(messaging.mark_read(request.auth.id, notification_id), 'Notification')
