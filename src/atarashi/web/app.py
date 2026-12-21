from fastapi import FastAPI
from fastapi.responses import JSONResponse

from ..config import Config
from ..store import InvalidCategory
from . import api, pages


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="Atarashi", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    @app.exception_handler(InvalidCategory)
    async def invalid_category(_, e: InvalidCategory):
        return JSONResponse({"detail": [{"loc": ["body", e.field], "msg": str(e)}]}, 422)

    app.include_router(api.router)
    app.include_router(pages.public)
    app.include_router(pages.router)
    return app
