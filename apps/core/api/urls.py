from ninja import NinjaAPI

from apps.common.authentication import authenticate_development_request

from .routes import router as system_router

api = NinjaAPI(
    title="Pravi Intranet API",
    version="1.0.0",
    docs_url="docs",
    auth=authenticate_development_request,
)
api.add_router("", system_router)
