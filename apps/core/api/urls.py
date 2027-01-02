from ninja import NinjaAPI

from apps.assistant.api.routes import router as assistant_router
from apps.common.authentication import GoogleSessionAuth
from apps.hrms.api.routes import router as hrms_router
from apps.people.api.routes import router as people_router
from apps.recruitment.api.routes import router as recruitment_router, public_router
from apps.onboarding.api.routes import documents_router, own_router as my_onboarding_router, router as onboarding_router, public_router as welcome_router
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
api.add_router("/onboarding", onboarding_router)
api.add_router("/my-onboarding", my_onboarding_router)
api.add_router("/my-documents", documents_router)
api.add_router("/welcome", welcome_router)
