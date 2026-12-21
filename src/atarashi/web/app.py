import mimetypes
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import Config
from ..store import InvalidCategory
from . import accounts, api, pages, sources, telegram
from .templating import make_templates, render

HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


mimetypes.add_type("application/manifest+json", ".webmanifest")


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="Atarashi", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.templates = make_templates(config.tz)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    @app.exception_handler(InvalidCategory)
    async def invalid_category(_, e: InvalidCategory):
        return JSONResponse({"detail": [{"loc": ["body", e.field], "msg": str(e)}]}, 422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, e: HTTPException):
        if request.url.path.startswith("/api/"):
            return await http_exception_handler(request, e)
        if e.status_code == 401:
            if "HX-Request" in request.headers:
                return Response(status_code=401, headers={"HX-Redirect": "/login"})
            return RedirectResponse("/login", 303)
        return render(request, "error.html", e.status_code, message=e.detail)

    app.include_router(api.router)
    app.include_router(accounts.me)
    app.include_router(accounts.api)
    app.include_router(sources.api)
    app.include_router(sources.pages)
    app.include_router(sources.key_pages)
    app.include_router(telegram.bot)
    app.include_router(telegram.link)
    app.include_router(accounts.pages)
    app.include_router(pages.public)
    app.include_router(pages.router)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"))
    return app
