from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse

from .. import auth
from .deps import COOKIE, Conn, CurrentSession, Settings, require_csrf

public = APIRouter(include_in_schema=False)
router = APIRouter(include_in_schema=False, dependencies=[Depends(require_csrf)])


@public.post("/login")
def login(password: Annotated[str, Form(max_length=1000)], conn: Conn, config: Settings):
    try:
        if not auth.check_password(conn, password):
            raise HTTPException(401, "Password salah")
    except auth.TooManyAttempts:
        raise HTTPException(429, "Terlalu banyak percobaan. Coba lagi 15 menit lagi.") from None
    response = RedirectResponse("/", 303)
    response.set_cookie(
        COOKIE, auth.create_session(conn), max_age=int(auth.SESSION_AGE.total_seconds()),
        httponly=True, samesite="lax", secure=config.https,
    )
    return response


@router.post("/logout")
def logout(conn: Conn, session: CurrentSession):
    auth.end_session(conn, session)
    response = RedirectResponse("/login", 303)
    response.delete_cookie(COOKIE)
    return response
