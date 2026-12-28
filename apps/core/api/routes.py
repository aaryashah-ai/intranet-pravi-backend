from ninja import Router

from .schemas import HealthOut

router = Router(tags=["system"])


@router.get("/health/", response=HealthOut, auth=None)
def health(request):
    return {"status": "ok", "service": "pravi-intranet-api"}
