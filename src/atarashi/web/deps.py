"""Dependensi bersama untuk API dan halaman."""
import hmac
from typing import Annotated

import sqlite3
from fastapi import Depends, HTTPException, Path, Request

from ..auth import Session, find_session
from ..config import Config
from ..db import connect
from ..store import enqueue

COOKIE = "session"


def get_config(request: Request) -> Config:
    return request.app.state.config


def get_conn(request: Request):
    conn = connect(request.app.state.config.db_path)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Settings = Annotated[Config, Depends(get_config)]
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


def current_session(request: Request, conn: Conn) -> Session:
    session = find_session(conn, request.cookies.get(COOKIE))
    if session is None:
        raise HTTPException(401, "Belum masuk")
    request.state.session = session
    return session


CurrentSession = Annotated[Session, Depends(current_session)]


async def require_csrf(request: Request, session: CurrentSession) -> None:
    if request.method in ("GET", "HEAD"):
        return
    sent = request.headers.get("X-CSRF-Token")
    if sent is None and "form" in request.headers.get("content-type", ""):
        sent = (await request.form()).get("csrf")
    if not isinstance(sent, str) or not hmac.compare_digest(sent.encode(), session.csrf.encode()):
        raise HTTPException(403, "Token CSRF tidak valid")


def require_superadmin(session: CurrentSession) -> None:
    if not session.is_superadmin:
        raise HTTPException(403, "Khusus superadmin")


def wake_worker(config: Config) -> None:
    config.trigger_path.touch()


def request_work(conn, config: Config, kind: str, category_id: int | None = None) -> int:
    """Antrekan pekerjaan dan bangunkan worker lewat file pemicu yang dipantau systemd."""
    job_id = enqueue(conn, kind, category_id)
    wake_worker(config)
    return job_id
