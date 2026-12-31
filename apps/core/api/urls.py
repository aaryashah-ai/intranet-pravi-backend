from ninja import NinjaAPI

from apps.assistant.api.routes import router as assistant_router
from apps.common.authentication import GoogleSessionAuth
from apps.hrms.api.routes import router as hrms_router
from apps.people.api.routes import router as people_router
from apps.recruitment.api.routes import router as recruitment_router, public_router
from .routes import router as system_router

api = NinjaAPI(
    title="Pravi Intranet API",
    version="1.0.0",
    docs_url="docs",
    auth=GoogleSessionAuth(),
)

api.add_router("", system_router)
api.add_router("/people", people_router)
api.add_router("/recruitment", recruitment_router)
api.add_router("/careers", public_router)
api.add_router("/hrms", hrms_router)
api.add_router("/ai", assistant_router)