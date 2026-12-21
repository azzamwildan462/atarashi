from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates

MONTHS = "Jan Feb Mar Apr Mei Jun Jul Agu Sep Okt Nov Des".split()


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
    session = getattr(request.state, "session", None)
    context = {"me": session, "csrf": session.csrf if session else None, **context}
    return request.app.state.templates.TemplateResponse(request, name, context, status_code)
