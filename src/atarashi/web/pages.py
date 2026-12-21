import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from .. import auth, store
from ..models import Category, Keyword
from .deps import COOKIE, Conn, CurrentSession, Id, Settings, require_csrf, request_work

MONTHS = "Jan Feb Mar Apr Mei Jun Jul Agu Sep Okt Nov Des".split()
BLANK = Category(None, "", "", (), (), ())
State = Literal["all", "unread", "saved"]

public = APIRouter(include_in_schema=False)
router = APIRouter(include_in_schema=False, dependencies=[Depends(require_csrf)])


def make_templates(tz: str) -> Jinja2Templates:
    zone = ZoneInfo(tz)

    def local(value: str) -> datetime:
        return datetime.fromisoformat(value).astimezone(zone)

    def date(value: str) -> str:
        d = local(value)
        return f"{d.day} {MONTHS[d.month - 1]} {d.year}"

    def moment(value: str | None) -> str:
        return f"{date(value)}, {local(value):%H:%M}" if value else "belum pernah"

    def authors(names: list[str]) -> str:
        return ", ".join(names[:3]) + (" dkk." if len(names) > 3 else "")

    templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
    templates.env.filters.update(date=date, moment=moment, authors=authors)
    return templates


def render(request: Request, name: str, status_code: int = 200, **context) -> Response:
    return request.app.state.templates.TemplateResponse(request, name, context, status_code)


# --- masuk dan keluar ------------------------------------------------------

@public.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@public.post("/login")
def login(
    request: Request, password: Annotated[str, Form(max_length=1000)], conn: Conn, config: Settings
):
    try:
        if not auth.check_password(conn, password):
            return render(request, "login.html", 401, error="Password salah")
    except auth.TooManyAttempts:
        message = "Terlalu banyak percobaan. Coba lagi 15 menit lagi."
        return render(request, "login.html", 429, error=message)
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


# --- daftar paper ----------------------------------------------------------

@router.get("/")
def home(
    request: Request, conn: Conn, session: CurrentSession,
    state: State = "unread", q: str = Query("", max_length=200), cursor: str | None = None,
):
    return _paper_list(request, conn, session, None, state, q, cursor)


@router.get("/c/{category_id}")
def category_page(
    request: Request, category_id: Id, conn: Conn, session: CurrentSession,
    state: State = "unread", q: str = Query("", max_length=200), cursor: str | None = None,
):
    return _paper_list(request, conn, session, _category(conn, category_id), state, q, cursor)


def _paper_list(request, conn, session, category, state, q, cursor):
    try:
        papers, next_cursor = store.list_papers(
            conn, category.id if category else None, state, q, cursor, matched_only=True
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    base = f"/c/{category.id}" if category else "/"
    more = None
    if next_cursor:
        more = f"{base}?{urlencode({'state': state, 'q': q, 'cursor': next_cursor})}"
    if cursor and "HX-Request" in request.headers:
        return render(request, "_papers.html", papers=papers, more=more)
    total, unread = store.unread_counts(conn)
    return render(
        request, "home.html", csrf=session.csrf, papers=papers, more=more, base=base,
        category=category, categories=store.list_categories(conn), total=total, unread=unread,
        state=state, q=q, status=store.status(conn), up_to=store.newest_paper_id(conn),
    )


@router.post("/papers/{paper_id}/state")
def paper_state(
    request: Request, paper_id: Id, conn: Conn,
    read: Annotated[bool | None, Form()] = None, saved: Annotated[bool | None, Form()] = None,
):
    store.set_state(conn, paper_id, read=read, saved=saved)
    paper = store.get_paper(conn, paper_id)
    if paper is None:
        raise HTTPException(404, "Paper tidak ditemukan")
    return render(request, "_card.html", p=paper)


@router.post("/read-all")
def read_all(
    conn: Conn, up_to: Annotated[int, Form(ge=0, le=2**63 - 1)],
    category_id: Annotated[str, Form()] = "", state: Annotated[State, Form()] = "unread",
    q: Annotated[str, Form(max_length=200)] = "",
):
    category = _category(conn, int(category_id)) if re.fullmatch(r"\d{1,18}", category_id) else None
    store.mark_all_read(conn, category.id if category else None, state, q, up_to)
    base = f"/c/{category.id}" if category else "/"
    return RedirectResponse(f"{base}?{urlencode({'state': state, 'q': q})}", 303)


@router.get("/progress")
def progress(request: Request, conn: Conn):
    status = store.status(conn)
    response = render(request, "_progress.html", status=status)
    if not status["pending_jobs"]:
        response.headers["HX-Refresh"] = "true"
    return response


# --- kategori --------------------------------------------------------------

def _category(conn, category_id: int) -> Category:
    category = store.get_category(conn, category_id)
    if category is None:
        raise HTTPException(404, "Kategori tidak ditemukan")
    return category


def _form_view(c: Category) -> dict:
    return {
        "id": c.id, "name": c.name, "description": c.description,
        "keywords": [(k.text, str(k.weight)) for k in c.keywords],
        "excluded": ", ".join(c.excluded), "arxiv_fields": ", ".join(c.arxiv_fields),
        "threshold": str(c.threshold), "active": c.active,
    }


def _parse_form(view: dict) -> Category:
    def number(field: str, text: str, message: str) -> int:
        if not re.fullmatch(r"[0-9]{1,3}", text.strip()):
            raise store.InvalidCategory(field, message)
        return int(text)

    def items(text: str) -> tuple[str, ...]:
        return tuple(dict.fromkeys(part.strip() for part in text.split(",") if part.strip()))

    return Category(
        id=view["id"], name=view["name"], description=view["description"],
        keywords=tuple(
            Keyword(text.strip(), number("keywords", weight, "Bobot harus angka 1 sampai 5"))
            for text, weight in view["keywords"] if text.strip()
        ),
        excluded=items(view["excluded"]), arxiv_fields=items(view["arxiv_fields"]),
        threshold=number("threshold", view["threshold"], "Ambang harus angka 0 sampai 100"),
        active=view["active"],
    )


@router.get("/categories/new")
def new_category(request: Request, session: CurrentSession):
    return render(request, "category_form.html", csrf=session.csrf, c=_form_view(BLANK))


@router.get("/categories/{category_id}/edit")
def edit_category(request: Request, category_id: Id, conn: Conn, session: CurrentSession):
    view = _form_view(_category(conn, category_id))
    return render(request, "category_form.html", csrf=session.csrf, c=view)


@router.post("/categories/new")
async def create_category(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    return await _save_category(request, conn, config, session, None)


@router.post("/categories/{category_id}/edit")
async def update_category(
    request: Request, category_id: Id, conn: Conn, config: Settings, session: CurrentSession
):
    _category(conn, category_id)
    return await _save_category(request, conn, config, session, category_id)


async def _save_category(request, conn, config, session, category_id):
    form = await request.form()
    texts = [str(v) for v in form.getlist("kw_text")]
    weights = [str(v) for v in form.getlist("kw_weight")]
    view = {
        "id": category_id,
        **{f: str(form.get(f, "")).strip()
           for f in ("name", "description", "excluded", "arxiv_fields", "threshold")},
        "keywords": [(t, w) for t, w in zip(texts, weights) if t.strip()],
        "active": "active" in form,
    }
    try:
        saved_id = store.save_category(conn, _parse_form(view))
    except store.InvalidCategory as e:
        return render(
            request, "category_form.html", 422, csrf=session.csrf, c=view,
            error=str(e), error_field=e.field,
        )
    request_work(conn, config, "refresh_category", saved_id)
    return RedirectResponse(f"/c/{saved_id}", 303)


@router.post("/categories/{category_id}/delete")
def delete_category(category_id: Id, conn: Conn):
    _category(conn, category_id)
    store.delete_category(conn, category_id)
    return RedirectResponse("/", 303)


# --- pengaturan ------------------------------------------------------------

def _settings(request, conn, session, status_code=200, **context):
    return render(
        request, "settings.html", status_code, csrf=session.csrf,
        status=store.status(conn), runs=store.list_runs(conn), **context,
    )


@router.get("/settings")
def settings(request: Request, conn: Conn, session: CurrentSession):
    return _settings(request, conn, session)


@router.post("/settings/run")
def run_now(conn: Conn, config: Settings):
    request_work(conn, config, "run_now")
    return RedirectResponse("/settings", 303)


@router.post("/settings/password")
def change_password(
    request: Request, conn: Conn, session: CurrentSession,
    old: Annotated[str, Form(max_length=1000)], new: Annotated[str, Form(max_length=1000)],
):
    try:
        if not auth.check_password(conn, old):
            return _settings(request, conn, session, 422, error="Password lama salah")
        auth.set_password(conn, new)
    except auth.TooManyAttempts:
        message = "Terlalu banyak percobaan. Coba lagi 15 menit lagi."
        return _settings(request, conn, session, 429, error=message)
    except ValueError as e:
        return _settings(request, conn, session, 422, error=str(e))
    return RedirectResponse("/login", 303)
