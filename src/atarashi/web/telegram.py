"""Halaman untuk memasang bot (superadmin) dan menghubungkan akun sendiri."""
from contextlib import contextmanager
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from .. import notifier
from ..keyfile import read_key, write_key
from ..telegram import Telegram, TelegramError
from .accounts import accounts_view
from .deps import Conn, CurrentSession, Settings, require_csrf, require_superadmin
from .pages import settings_view

bot = APIRouter(
    prefix="/accounts/telegram", include_in_schema=False,
    dependencies=[Depends(require_csrf), Depends(require_superadmin)],
)
link = APIRouter(
    prefix="/settings/telegram", include_in_schema=False, dependencies=[Depends(require_csrf)]
)


@contextmanager
def _telegram(request: Request, token: str | None):
    if token is None:
        raise TelegramError("Bot Telegram belum dipasang superadmin")
    transport = getattr(request.app.state, "telegram_transport", None)
    with httpx.Client(timeout=10, transport=transport) as http:
        yield Telegram(http, token)


@bot.post("")
def install(
    request: Request, conn: Conn, config: Settings, token: Annotated[str, Form(max_length=200)]
):
    token = token.strip()
    try:
        with _telegram(request, token) as telegram:
            username = telegram.username()
    except TelegramError as e:
        return accounts_view(request, conn, config, 422, error=str(e))
    write_key(config.telegram_token_path, token)
    notifier.use_bot(conn, username)
    return RedirectResponse("/accounts", 303)


@bot.post("/remove")
def remove(config: Settings):
    config.telegram_token_path.unlink(missing_ok=True)
    return RedirectResponse("/accounts", 303)


@link.post("/start")
def start(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    if read_key(config.telegram_token_path) is None:
        return settings_view(request, conn, config, session, 422, error="Bot Telegram belum dipasang superadmin")
    notifier.start_link(conn, session.user_id)
    return RedirectResponse("/settings#telegram", 303)


@link.post("/check")
def check(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    try:
        with _telegram(request, read_key(config.telegram_token_path)) as telegram:
            notifier.collect_links(conn, telegram)
    except TelegramError as e:
        return settings_view(request, conn, config, session, 502, error=str(e))
    if notifier.get_link(conn, session.user_id)["chat_id"] is None:
        message = "Telegram belum terhubung. Buka tautannya, tekan Start, lalu coba lagi."
        return settings_view(request, conn, config, session, 422, error=message)
    return RedirectResponse("/settings#telegram", 303)


@link.post("/hour")
def hour(conn: Conn, session: CurrentSession, hour: Annotated[int, Form(ge=0, le=23)]):
    notifier.set_digest_hour(conn, session.user_id, hour)
    return RedirectResponse("/settings#telegram", 303)


@link.post("/test")
def test(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    try:
        with _telegram(request, read_key(config.telegram_token_path)) as telegram:
            notifier.send(conn, telegram, session.user_id, "Pesan uji dari Atarashi. Notifikasi berjalan.")
    except TelegramError as e:
        return settings_view(request, conn, config, session, 502, error=str(e))
    return RedirectResponse("/settings#telegram", 303)


@link.post("/unlink")
def unlink(conn: Conn, session: CurrentSession):
    notifier.unlink(conn, session.user_id)
    return RedirectResponse("/settings#telegram", 303)
