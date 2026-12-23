import json
from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import store
from ..models import Category, Entity, Keyword
from .deps import Conn, CurrentSession, Id, Settings, rate_paper, require_csrf, request_work, wake_worker

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_csrf)])


class KeywordBody(BaseModel):
    text: str
    weight: int = 1


class EntityBody(BaseModel):
    """Kampus atau penulis dari /lookup."""
    id: str
    name: str


class CategoryBody(BaseModel):
    name: str
    description: str = Field("", max_length=2000)
    keywords: list[KeywordBody] = Field([], max_length=100)
    excluded: list[str] = Field([], max_length=100)
    arxiv_fields: list[str] = Field([], max_length=20)
    threshold: int = 50
    active: bool = True
    semantic: bool = True
    notify: bool = True
    notify_instant: bool = False
    institutions: list[EntityBody] = Field([], max_length=20)
    authors: list[EntityBody] = Field([], max_length=20)
    journals: bool = False


class CategoryPatch(BaseModel):
    name: str | None = None
    description: str | None = Field(None, max_length=2000)
    keywords: list[KeywordBody] | None = Field(None, max_length=100)
    excluded: list[str] | None = Field(None, max_length=100)
    arxiv_fields: list[str] | None = Field(None, max_length=20)
    threshold: int | None = None
    active: bool | None = None
    semantic: bool | None = None
    notify: bool | None = None
    notify_instant: bool | None = None
    institutions: list[EntityBody] | None = Field(None, max_length=20)
    authors: list[EntityBody] | None = Field(None, max_length=20)
    journals: bool | None = None


class StateBody(BaseModel):
    read: bool | None = None
    saved: bool | None = None


class FeedbackBody(BaseModel):
    relevant: bool | None  # null membatalkan penilaian


def _fields(body: BaseModel) -> dict:
    """Isian yang benar-benar dikirim, dalam bentuk yang dipakai `Category`."""
    values = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "keywords" in values:
        values["keywords"] = tuple(Keyword(k["text"], k.get("weight", 1)) for k in values["keywords"])
    for name in ("institutions", "authors"):
        if name in values:
            values[name] = tuple(Entity(**e) for e in values[name])
    for name in ("excluded", "arxiv_fields"):
        if name in values:
            values[name] = tuple(values[name])
    return values


def _found(value, label: str):
    if value is None:
        raise HTTPException(404, f"{label} tidak ditemukan")
    return value


def _save(conn, config, category: Category) -> dict:
    category_id = store.save_category(conn, category)
    job_id = request_work(conn, config, "refresh_category", category_id)
    return {"category": store.get_category(conn, category_id), "job_id": job_id}


@router.get("/categories")
def categories(conn: Conn, session: CurrentSession) -> list[Category]:
    return store.list_categories(conn, session.user_id)


@router.post("/categories", status_code=201)
def create_category(body: CategoryBody, conn: Conn, session: CurrentSession, config: Settings):
    blank = Category(None, session.user_id, "", "", (), (), ())
    return _save(conn, config, replace(blank, **_fields(body)))


@router.post("/categories/preview", status_code=202)
def preview_category(body: CategoryBody, conn: Conn, config: Settings, session: CurrentSession):
    """Uji filter tanpa menyimpannya; hasilnya ada di `result` pada /jobs/{job_id}."""
    blank = Category(None, session.user_id, "", "", (), (), ())
    job_id = store.enqueue_preview(conn, replace(blank, **_fields(body)))
    wake_worker(config)
    return {"job_id": job_id}


@router.get("/categories/{category_id}")
def category(category_id: Id, conn: Conn, session: CurrentSession) -> Category:
    return _found(store.get_category(conn, category_id, session.user_id), "Kategori")


@router.patch("/categories/{category_id}")
def update_category(category_id: Id, body: CategoryPatch, conn: Conn, session: CurrentSession, config: Settings):
    old = _found(store.get_category(conn, category_id, session.user_id), "Kategori")
    return _save(conn, config, replace(old, **_fields(body)))


@router.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: Id, conn: Conn, session: CurrentSession) -> None:
    _found(store.get_category(conn, category_id, session.user_id), "Kategori")
    store.delete_category(conn, category_id)


@router.get("/papers")
def papers(
    conn: Conn,
    session: CurrentSession,
    category: int | None = Query(None, ge=1, le=2**63 - 1),
    state: Literal["all", "unread", "read", "saved"] = "all",
    q: str = Query("", max_length=200),
    cursor: str | None = None,
):
    try:
        rows, next_cursor = store.list_papers(
            conn, session.user_id, category, state, q, cursor
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"papers": rows, "next_cursor": next_cursor}


@router.get("/papers/{paper_id}")
def paper(paper_id: Id, conn: Conn, session: CurrentSession):
    return _found(store.get_paper(conn, session.user_id, paper_id), "Paper")


@router.patch("/papers/{paper_id}/state")
def paper_state(paper_id: Id, body: StateBody, conn: Conn, session: CurrentSession):
    paper = _found(store.get_paper(conn, session.user_id, paper_id), "Paper")
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    store.set_state(conn, session.user_id, paper_id, **changes)
    return paper | changes


@router.put("/categories/{category_id}/papers/{paper_id}/feedback")
def rate(category_id: Id, paper_id: Id, body: FeedbackBody, conn: Conn, session: CurrentSession):
    return _found(rate_paper(conn, session.user_id, category_id, paper_id, body.relevant), "Paper")


@router.get("/status")
def status(conn: Conn, session: CurrentSession):
    return store.status(conn, session.user_id)


@router.post("/runs", status_code=202)
def run_now(conn: Conn, session: CurrentSession, config: Settings):
    return {"job_id": request_work(conn, config, "run_now")}


@router.get("/jobs/{job_id}")
def job(job_id: Id, conn: Conn, session: CurrentSession):
    job = _found(store.get_job(conn, job_id, session.user_id), "Pekerjaan")
    return job | {"result": json.loads(job["result"]) if job["result"] else None}


@router.get("/openapi.json", include_in_schema=False)
def openapi(request: Request):
    return JSONResponse(request.app.openapi())
