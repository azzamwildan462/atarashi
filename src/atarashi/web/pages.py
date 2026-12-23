import json
import re
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response

from .. import auth, notifier, store
from ..auth import Session
from ..models import Category, Entity, Keyword
from ..keyfile import read_key
from .deps import COOKIE, Conn, CurrentSession, Id, Settings, rate_paper, require_csrf, request_work, wake_worker
from .templating import render

State = Literal["all", "unread", "read", "saved"]
PER_PAGE = (5, 10, 20, 50)
Page = Annotated[int, Query(ge=1, le=100_000)]

public = APIRouter(include_in_schema=False)
router = APIRouter(include_in_schema=False, dependencies=[Depends(require_csrf)])


# --- masuk dan keluar ------------------------------------------------------

@public.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@public.post("/login")
def login(
    request: Request, conn: Conn, config: Settings,
    username: Annotated[str, Form(max_length=100)], password: Annotated[str, Form(max_length=1000)],
):
    try:
        user_id = auth.authenticate(conn, username, password)
    except auth.TooManyAttempts:
        message = "Terlalu banyak percobaan. Coba lagi 15 menit lagi."
        return render(request, "login.html", 429, error=message, username=username)
    if user_id is None:
        message = "Username atau password salah"
        return render(request, "login.html", 401, error=message, username=username)
    response = RedirectResponse("/", 303)
    response.set_cookie(
        COOKIE, auth.create_session(conn, user_id, request.headers.get("User-Agent", "")),
        max_age=int(auth.SESSION_AGE.total_seconds()),
        httponly=True, samesite="lax", secure=config.https,
    )
    return response


@router.post("/logout")
def logout(conn: Conn, session: CurrentSession):
    auth.end_device(conn, session, session.id)
    response = RedirectResponse("/login", 303)
    response.delete_cookie(COOKIE)
    return response


# --- daftar paper ----------------------------------------------------------

@router.get("/")
def home(
    request: Request, conn: Conn, session: CurrentSession,
    state: State = "unread", q: str = Query("", max_length=200), page: Page = 1, per: int = 10,
):
    return _paper_list(request, conn, session, None, state, q, page, per)


@router.get("/c/{category_id}")
def category_page(
    request: Request, category_id: Id, conn: Conn, session: CurrentSession,
    state: State = "unread", q: str = Query("", max_length=200), page: Page = 1, per: int = 10,
):
    return _paper_list(request, conn, session, _category(conn, session, category_id), state, q, page, per)


def _paper_list(request, conn, session, category, state, q, page, per):
    if per not in PER_PAGE:
        raise HTTPException(422, f"Jumlah per halaman harus salah satu dari {', '.join(map(str, PER_PAGE))}")
    try:
        papers, found = store.page_papers(
            conn, session.user_id, category.id if category else None, state, q, page, per
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    base = f"/c/{category.id}" if category else "/"
    pages = max(1, -(-found // per))

    def link(**changes):
        return f"{base}?{urlencode({'state': state, 'q': q, 'per': per, 'page': page} | changes)}"

    total, unread = store.unread_counts(conn, session.user_id)
    return render(
        request, "home.html", papers=papers, base=base, link=link, page=page, pages=pages, per=per,
        per_page=PER_PAGE, found=found,
        category=category, categories=store.list_categories(conn, session.user_id), total=total, unread=unread,
        state=state, q=q, status=store.status(conn, session.user_id), up_to=store.newest_paper_id(conn),
        telegram_linked=notifier.get_link(conn, session.user_id)["chat_id"] is not None,
    )


@router.post("/papers/{paper_id}/state")
def paper_state(
    request: Request, paper_id: Id, conn: Conn, session: CurrentSession,
    read: Annotated[bool | None, Form()] = None, saved: Annotated[bool | None, Form()] = None,
):
    paper = store.get_paper(conn, session.user_id, paper_id)
    if paper is None:
        raise HTTPException(404, "Paper tidak ditemukan")
    changes = {k: v for k, v in (("read", read), ("saved", saved)) if v is not None}
    store.set_state(conn, session.user_id, paper_id, **changes)
    return render(request, "_card.html", p=paper | changes)


@router.post("/papers/{paper_id}/feedback")
def feedback(
    request: Request, paper_id: Id, conn: Conn, session: CurrentSession,
    category_id: Annotated[int, Form(ge=1, le=2**63 - 1)], relevant: Annotated[Literal["", "0", "1"], Form()] = "",
):
    value = None if relevant == "" else relevant == "1"
    paper = rate_paper(conn, session.user_id, category_id, paper_id, value)
    if paper is None:
        raise HTTPException(404, "Paper tidak ditemukan")
    return render(request, "_card.html", p=paper)


@router.post("/read-all")
def read_all(
    conn: Conn, session: CurrentSession, up_to: Annotated[int, Form(ge=0, le=2**63 - 1)],
    category_id: Annotated[str, Form()] = "", state: Annotated[State, Form()] = "unread",
    q: Annotated[str, Form(max_length=200)] = "",
):
    category = _category(conn, session, int(category_id)) if re.fullmatch(r"\d{1,18}", category_id) else None
    store.mark_all_read(
        conn, session.user_id, category.id if category else None, state, q, up_to
    )
    base = f"/c/{category.id}" if category else "/"
    return RedirectResponse(f"{base}?{urlencode({'state': state, 'q': q})}", 303)


@router.get("/progress")
def progress(request: Request, conn: Conn, session: CurrentSession):
    status = store.status(conn, session.user_id)
    response = render(request, "_progress.html", status=status)
    if not status["pending_jobs"]:
        response.headers["HX-Refresh"] = "true"
    return response


# --- kategori --------------------------------------------------------------

def _category(conn, session: Session, category_id: int) -> Category:
    category = store.get_category(conn, category_id, session.user_id)
    if category is None:
        raise HTTPException(404, "Kategori tidak ditemukan")
    return category


def _form_view(c: Category) -> dict:
    return {
        "id": c.id, "name": c.name, "description": c.description,
        "keywords": [(k.text, str(k.weight)) for k in c.keywords],
        "excluded": ", ".join(c.excluded), "arxiv_fields": ", ".join(c.arxiv_fields),
        "threshold": str(c.threshold), "active": c.active,
        "semantic": c.semantic, "notify": c.notify, "notify_instant": c.notify_instant,
        "institutions": [f"{e.id}|{e.name}" for e in c.institutions],
        "authors": [f"{e.id}|{e.name}" for e in c.authors], "journals": c.journals,
    }


def _parse_form(user_id: int, view: dict) -> Category:
    def number(field: str, text: str, message: str) -> int:
        if not re.fullmatch(r"[0-9]{1,3}", text.strip()):
            raise store.InvalidCategory(field, message)
        return int(text)

    def items(text: str) -> tuple[str, ...]:
        return tuple(dict.fromkeys(part.strip() for part in text.split(",") if part.strip()))

    def entities(field: str) -> tuple[Entity, ...]:
        return tuple(Entity(id, name) for id, _, name in (v.partition("|") for v in view[field]))

    return Category(
        id=view["id"], user_id=user_id, name=view["name"], description=view["description"],
        keywords=tuple(
            Keyword(text.strip(), number("keywords", weight, "Bobot harus angka 1 sampai 5"))
            for text, weight in view["keywords"] if text.strip()
        ),
        excluded=items(view["excluded"]), arxiv_fields=items(view["arxiv_fields"]),
        threshold=number("threshold", view["threshold"], "Ambang harus angka 0 sampai 100"),
        active=view["active"], semantic=view["semantic"], notify=view["notify"],
        notify_instant=view["notify_instant"], journals=view["journals"],
        institutions=entities("institutions"), authors=entities("authors"),
    )


@router.get("/categories/new")
def new_category(request: Request, session: CurrentSession):
    blank = Category(None, session.user_id, "", "", (), (), ())
    return render(request, "category_form.html", c=_form_view(blank))


@router.get("/categories/{category_id}/edit")
def edit_category(request: Request, category_id: Id, conn: Conn, session: CurrentSession):
    view = _form_view(_category(conn, session, category_id))
    return render(request, "category_form.html", c=view)


@router.post("/categories/new")
async def create_category(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    return await _save_category(request, conn, config, session, None)


@router.post("/categories/{category_id}/edit")
async def update_category(
    request: Request, category_id: Id, conn: Conn, config: Settings, session: CurrentSession
):
    _category(conn, session, category_id)
    return await _save_category(request, conn, config, session, category_id)


async def _read_form(request: Request, category_id: int | None) -> dict:
    form = await request.form()
    texts = [str(v) for v in form.getlist("kw_text")]
    weights = [str(v) for v in form.getlist("kw_weight")]
    return {
        "id": category_id,
        **{f: str(form.get(f, "")).strip()
           for f in ("name", "description", "excluded", "arxiv_fields", "threshold")},
        "keywords": [(t, w) for t, w in zip(texts, weights) if t.strip()],
        "active": "active" in form, "semantic": "semantic" in form, "notify": "notify" in form,
        "notify_instant": form.get("notify_instant") == "1", "journals": "journals" in form,
        "institutions": [str(v) for v in form.getlist("institution")],
        "authors": [str(v) for v in form.getlist("author")],
    }


@router.post("/categories/preview")
async def start_preview(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    try:
        category = _parse_form(session.user_id, await _read_form(request, None))
        job_id = store.enqueue_preview(conn, category)
    except store.InvalidCategory as e:
        # 200 karena htmx tidak menampilkan isi respons 4xx.
        return render(request, "_preview.html", error=str(e))
    wake_worker(config)
    return render(request, "_preview.html", job_id=job_id)


@router.get("/categories/preview/{job_id}")
def show_preview(request: Request, job_id: Id, conn: Conn, session: CurrentSession):
    job = store.get_job(conn, job_id, session.user_id)
    if job is None:
        raise HTTPException(404, "Hasil uji tidak ditemukan")
    if job["status"] in ("queued", "running"):
        return render(request, "_preview.html", job_id=job_id)
    if job["error"]:
        return render(request, "_preview.html", error=job["error"])
    return render(request, "_preview.html", r=json.loads(job["result"]))


async def _save_category(request, conn, config, session, category_id):
    view = await _read_form(request, category_id)
    try:
        saved_id = store.save_category(conn, _parse_form(session.user_id, view))
    except store.InvalidCategory as e:
        return render(
            request, "category_form.html", 422, c=view,
            error=str(e), error_field=e.field,
        )
    request_work(conn, config, "refresh_category", saved_id)
    return RedirectResponse(f"/c/{saved_id}", 303)


@router.post("/categories/{category_id}/notify")
def toggle_notify(
    category_id: Id, conn: Conn, session: CurrentSession, on: Annotated[bool, Form()]
):
    _category(conn, session, category_id)
    store.set_notify(conn, session.user_id, category_id, on)
    return RedirectResponse(f"/c/{category_id}", 303)


@router.post("/categories/{category_id}/delete")
def delete_category(category_id: Id, conn: Conn, session: CurrentSession):
    _category(conn, session, category_id)
    store.delete_category(conn, category_id)
    return RedirectResponse("/", 303)


# --- pengaturan ------------------------------------------------------------

def settings_view(request, conn, config, session, status_code=200, **context):
    has_bot = read_key(config.telegram_token_path) is not None
    return render(
        request, "settings.html", status_code, tz=config.tz,
        bot=store.get_setting(conn, "telegram_bot") if has_bot else None,
        telegram=notifier.get_link(conn, session.user_id),
        status=store.status(conn, session.user_id), devices=auth.list_devices(conn, session),
        tokens=auth.list_tokens(conn, session.user_id), **context,
    )


@router.get("/settings")
def settings(request: Request, conn: Conn, config: Settings, session: CurrentSession):
    return settings_view(request, conn, config, session)


@router.post("/settings/run")
def run_now(conn: Conn, config: Settings):
    request_work(conn, config, "run_now")
    return RedirectResponse("/settings", 303)


@router.post("/settings/password")
def change_password(
    request: Request, conn: Conn, config: Settings, session: CurrentSession,
    old: Annotated[str, Form(max_length=1000)], new: Annotated[str, Form(max_length=1000)],
):
    try:
        if auth.authenticate(conn, session.username, old) is None:
            return settings_view(request, conn, config, session, 422, error="Password lama salah")
        auth.set_password(conn, session.user_id, new)
    except auth.TooManyAttempts:
        message = "Terlalu banyak percobaan. Coba lagi 15 menit lagi."
        return settings_view(request, conn, config, session, 429, error=message)
    except ValueError as e:
        return settings_view(request, conn, config, session, 422, error=str(e))
    return RedirectResponse("/login", 303)


@router.post("/settings/devices/{device_id}/end")
def end_device(device_id: Id, conn: Conn, session: CurrentSession):
    if not auth.end_device(conn, session, device_id):
        raise HTTPException(404, "Perangkat tidak ditemukan")
    return RedirectResponse("/settings", 303)


@router.post("/settings/tokens")
def create_token(
    request: Request, conn: Conn, config: Settings, session: CurrentSession,
    name: Annotated[str, Form(max_length=200)] = "",
):
    try:
        token = auth.create_token(conn, session.user_id, name)
    except ValueError as e:
        return settings_view(request, conn, config, session, 422, error=str(e))
    response = settings_view(request, conn, config, session, new_token=token)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/settings/tokens/{token_id}/end")
def end_token(token_id: Id, conn: Conn, session: CurrentSession):
    if not auth.end_token(conn, session.user_id, token_id):
        raise HTTPException(404, "Token tidak ditemukan")
    return RedirectResponse("/settings#tokens", 303)
