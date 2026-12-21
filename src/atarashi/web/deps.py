"""Dependensi bersama untuk API dan halaman."""
import hmac
from typing import Annotated

import sqlite3
from fastapi import Depends, HTTPException, Path, Request

from ..auth import Session, find_session, find_token
from ..config import Config
from ..db import connect
from .. import store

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
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and request.url.path.startswith("/api/v1/"):
        session = find_token(conn, token.strip())
    else:
        session = find_session(conn, request.cookies.get(COOKIE))
    if session is None:
        raise HTTPException(401, "Belum masuk")
    request.state.session = session
    return session


CurrentSession = Annotated[Session, Depends(current_session)]


async def require_csrf(request: Request, session: CurrentSession) -> None:
    # Browser tidak pernah mengirim token sendiri, jadi token tidak butuh perlindungan CSRF.
    if request.method in ("GET", "HEAD") or session.via_token:
        return
    sent = request.headers.get("X-CSRF-Token")
    if sent is None and "form" in request.headers.get("content-type", ""):
        sent = (await request.form()).get("csrf")
    if not isinstance(sent, str) or not hmac.compare_digest(sent.encode(), session.csrf.encode()):
        raise HTTPException(403, "Token CSRF tidak valid")


def require_superadmin(session: CurrentSession) -> None:
    if not session.is_superadmin or session.via_token:
        raise HTTPException(403, "Khusus superadmin yang masuk lewat browser")


def wake_worker(config: Config) -> None:
    config.trigger_path.touch()


def request_work(conn, config: Config, kind: str, category_id: int | None = None) -> int:
    """Antrekan pekerjaan dan bangunkan worker lewat file pemicu yang dipantau systemd."""
    job_id = store.enqueue(conn, kind, category_id)
    wake_worker(config)
    return job_id


def rate_paper(conn, user_id: int, category_id: int, paper_id: int, relevant: bool | None) -> dict | None:
    """Nilai paper di kategori milik akun ini; None jika paper itu tidak ada di sana."""
    paper = store.get_paper(conn, user_id, paper_id)
    if paper is None or all(m["category_id"] != category_id for m in paper["matches"]):
        return None
    store.set_feedback(conn, category_id, paper_id, relevant)
    if relevant is False:
        store.set_state(conn, user_id, paper_id, read=True)
    return store.get_paper(conn, user_id, paper_id)
