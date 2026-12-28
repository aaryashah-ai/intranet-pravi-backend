from ninja import NinjaAPI

from .routes import router as system_router

api = NinjaAPI(title="Pravi Intranet API", version="1.0.0", docs_url="docs")
api.add_router("", system_router)
