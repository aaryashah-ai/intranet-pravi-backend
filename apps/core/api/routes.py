from ninja import Router

from apps.common.authentication import AuthenticatedUser

from .schemas import CurrentUserOut, HealthOut

router = Router(tags=["system"])


@router.get("/health/", response=HealthOut, auth=None)
def health(request):
    return {"status": "ok", "service": "pravi-intranet-api"}


@router.get("/me/", response=CurrentUserOut)
def current_user(request):
    user: AuthenticatedUser = request.auth
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "permissions": sorted(user.permissions),
    }
