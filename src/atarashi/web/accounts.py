"""Kelola akun (khusus superadmin) dan perangkat milik sendiri."""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from .. import auth, store
from ..keyfile import read_key
from .deps import Conn, CurrentSession, Id, Settings, require_csrf, require_superadmin, wake_worker
from .templating import render

me = APIRouter(prefix="/api/v1", dependencies=[Depends(require_csrf)])
api = APIRouter(
    prefix="/api/v1/accounts", dependencies=[Depends(require_csrf), Depends(require_superadmin)]
)
pages = APIRouter(
    prefix="/accounts", include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_superadmin)],
)

Password = Annotated[str, Form(max_length=1000)]


class AccountBody(BaseModel):
    username: str
    password: str


class AccountPatch(BaseModel):
    password: str | None = None
    active: bool | None = None


@me.get("/me")
def whoami(session: CurrentSession):
    return {"username": session.username, "role": session.role}


@me.get("/devices")
def devices(conn: Conn, session: CurrentSession):
    return auth.list_devices(conn, session)


@me.delete("/devices/{device_id}", status_code=204)
def end_device(device_id: Id, conn: Conn, session: CurrentSession) -> None:
    if session.via_token:
        raise HTTPException(403, "Kelola perangkat lewat browser")
    if not auth.end_device(conn, session, device_id):
        raise HTTPException(404, "Perangkat tidak ditemukan")


def _account(conn, user_id: int) -> dict:
    account = next((u for u in auth.list_users(conn) if u["id"] == user_id), None)
    if account is None:
        raise HTTPException(404, "Akun tidak ditemukan")
    return account


def _set_active(conn, config, user_id: int, active: bool) -> None:
    auth.set_active(conn, user_id, active)
    if active:
        wake_worker(config)


# --- API ---------------------------------------------------------------------

@api.get("")
def accounts(conn: Conn):
    return auth.list_users(conn)


@api.post("", status_code=201)
def create_account(body: AccountBody, conn: Conn):
    try:
        return _account(conn, auth.create_user(conn, body.username, body.password))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@api.patch("/{user_id}")
def update_account(user_id: Id, body: AccountPatch, conn: Conn, config: Settings):
    _account(conn, user_id)
    try:
        if body.active is not None:
            _set_active(conn, config, user_id, body.active)
        if body.password is not None:
            auth.set_password(conn, user_id, body.password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return _account(conn, user_id)


@api.delete("/{user_id}", status_code=204)
def delete_account(user_id: Id, conn: Conn) -> None:
    _account(conn, user_id)
    try:
        auth.delete_user(conn, user_id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


# --- halaman -----------------------------------------------------------------

def accounts_view(request: Request, conn, config, status_code: int = 200, **context):
    bot = store.get_setting(conn, "telegram_bot") if read_key(config.telegram_token_path) else None
    return render(
        request, "accounts.html", status_code, bot=bot,
        has_openalex_key=read_key(config.openalex_key_path) is not None,
        bot_error=store.get_setting(conn, "telegram_error") if bot else None,
        accounts=auth.list_users(conn),
        stale_sources=store.stale_source_count(conn), runs=store.list_runs(conn), **context,
    )


def _apply(request: Request, conn, config, action):
    try:
        action()
    except ValueError as e:
        return accounts_view(request, conn, config, 422, error=str(e))
    return RedirectResponse("/accounts", 303)


@pages.get("")
def accounts_page(request: Request, conn: Conn, config: Settings):
    return accounts_view(request, conn, config)


@pages.post("")
def create_from_page(
    request: Request, conn: Conn, config: Settings,
    username: Annotated[str, Form(max_length=100)], password: Password,
):
    return _apply(request, conn, config, lambda: auth.create_user(conn, username, password))


@pages.post("/{user_id}/password")
def reset_password(request: Request, user_id: Id, conn: Conn, config: Settings, password: Password):
    _account(conn, user_id)
    return _apply(request, conn, config, lambda: auth.set_password(conn, user_id, password))


@pages.post("/{user_id}/active")
def toggle(
    request: Request, user_id: Id, conn: Conn, config: Settings, active: Annotated[bool, Form()]
):
    _account(conn, user_id)
    return _apply(request, conn, config, lambda: _set_active(conn, config, user_id, active))


@pages.post("/{user_id}/delete")
def delete_from_page(request: Request, user_id: Id, conn: Conn, config: Settings):
    _account(conn, user_id)
    return _apply(request, conn, config, lambda: auth.delete_user(conn, user_id))
