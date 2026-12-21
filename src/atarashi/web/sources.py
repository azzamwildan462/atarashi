"""Pencarian nama di OpenAlex, dan key-nya (superadmin)."""
from contextlib import contextmanager
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from ..arxiv import SourceError
from ..keyfile import read_key, write_key
from ..openalex import OpenAlex
from .accounts import accounts_view
from .deps import Conn, Settings, require_csrf, require_superadmin
from .templating import render

Kind = Literal["institutions", "authors"]
Text = Annotated[str, Query(max_length=100)]

api = APIRouter(prefix="/api/v1/lookup", dependencies=[Depends(require_csrf)])
pages = APIRouter(prefix="/lookup", include_in_schema=False, dependencies=[Depends(require_csrf)])
key_pages = APIRouter(
    prefix="/accounts/openalex", include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_superadmin)],
)


@contextmanager
def _openalex(request: Request, key: str | None):
    transport = getattr(request.app.state, "openalex_transport", None)
    with httpx.Client(timeout=10, transport=transport, headers={"User-Agent": "atarashi/0.1"}) as http:
        yield OpenAlex(http, key)


def _lookup(request, config, kind: str, q: str) -> list[dict]:
    if len(q.strip()) < 2:
        return []
    with _openalex(request, read_key(config.openalex_key_path)) as openalex:
        return openalex.lookup(kind, q.strip())


@api.get("/{kind}")
def lookup(request: Request, kind: Kind, config: Settings, q: Text = ""):
    try:
        return _lookup(request, config, kind, q)
    except SourceError as e:
        raise HTTPException(502, str(e)) from e


@pages.get("/{kind}")
def lookup_page(request: Request, kind: Kind, config: Settings, q: Text = ""):
    try:
        options = _lookup(request, config, kind, q)
    except SourceError as e:
        # 200 karena htmx tidak menampilkan isi respons 5xx.
        return render(request, "_lookup.html", error=str(e))
    field = {"institutions": "institution", "authors": "author"}[kind]
    return render(request, "_lookup.html", options=options, field=field, searched=len(q.strip()) >= 2)


@key_pages.post("")
def install(request: Request, conn: Conn, config: Settings, key: Annotated[str, Form(max_length=200)]):
    try:
        with _openalex(request, key.strip()) as openalex:
            openalex.lookup("institutions", "eth zurich")
    except SourceError as e:
        return accounts_view(request, conn, config, 422, error=str(e))
    write_key(config.openalex_key_path, key.strip())
    return RedirectResponse("/accounts", 303)


@key_pages.post("/remove")
def remove(config: Settings):
    config.openalex_key_path.unlink(missing_ok=True)
    return RedirectResponse("/accounts", 303)
