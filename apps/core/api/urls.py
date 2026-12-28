from ninja import NinjaAPI

from apps.common.authentication import authenticate_development_request
from apps.hrms.api.routes import router as hrms_router

from .routes import router as system_router

api = NinjaAPI(
    title="Pravi Intranet API",
    version="1.0.0",
    docs_url="docs",
    auth=authenticate_development_request,
)
api.add_router("", system_router)
api.add_router("hrms", hrms_router)
