"""OpenAlex: paper per kampus, penulis, atau kata kunci, termasuk yang terbit di luar arXiv."""
import html
import logging
import re
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime

import httpx

from .arxiv import SourceError
from .models import Paper

URL = "https://api.openalex.org"
PREFIX = "openalex:"
PAGE_SIZE = 100
MAX_PAGES = 100  # tanpa key, OpenAlex hanya membuka 10.000 hasil pertama
ATTEMPTS = 3
MAX_WAIT = 60.0
MAX_ABSTRACT = 10_000
TYPES = "article|preprint|review|book-chapter|book|dissertation|report"
FIELDS = (
    "id,doi,display_name,publication_date,authorships,abstract_inverted_index,"
    "primary_location,locations"
)

# httpx mencatat URL lengkap setiap permintaan, termasuk key.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


# --- membaca respons -------------------------------------------------------

def _short(url: str | None) -> str:
    return (url or "").rpartition("/")[2]


def _clean(text: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"</?[a-zA-Z][^<>]*>", "", text or "")).split())


def _abstract(index: dict | None) -> str:
    placed = sorted((at, word) for word, places in (index or {}).items() for at in places)
    return _clean(" ".join(word for _, word in placed))[:MAX_ABSTRACT]


def _arxiv_id(work: dict) -> str | None:
    links = [str(place.get("landing_page_url")) for place in work.get("locations") or []]
    for link in (str(work.get("doi")), *links):
        found = re.search(r"arxiv\.org/(?:abs|pdf)/([\w.-]+(?:/\d+)?)|10\.48550/arxiv\.([\w./-]+)", link, re.I)
        if found:
            return re.sub(r"(v\d+)?(\.pdf)?$", "", found[1] or found[2])
    return None


def parse_work(work: dict) -> Paper | None:
    """None jika data intinya belum lengkap di OpenAlex."""
    title, published = _clean(work.get("display_name")), work.get("publication_date")
    if not title or not published:
        return None
    openalex_id, arxiv_id = _short(work["id"]), _arxiv_id(work)
    doi = re.sub(r"^https?://doi\.org/", "", work.get("doi") or "", flags=re.I).lower() or None
    if doi and doi.startswith("10.48550/"):
        doi = None
    page = str((work.get("primary_location") or {}).get("landing_page_url"))
    if arxiv_id:
        url = f"https://arxiv.org/abs/{arxiv_id}"
    elif doi:
        url = f"https://doi.org/{doi}"
    else:
        url = page if page.startswith(("https://", "http://")) else f"https://openalex.org/{openalex_id}"
    authors, origins = [], set()
    for authorship in work.get("authorships") or []:
        author = authorship.get("author") or {}
        authors.append(_clean(author.get("display_name")))
        origins.add(_short(author.get("id")))
        for place in authorship.get("institutions") or []:
            # `lineage` memuat induknya, jadi lab di bawah sebuah kampus ikut terhitung.
            origins |= {_short(i) for i in [place.get("id"), *(place.get("lineage") or [])]}
    moment = f"{published}T00:00:00Z"
    return Paper(
        arxiv_id=arxiv_id, title=title, abstract=_abstract(work.get("abstract_inverted_index")),
        authors=tuple(filter(None, authors)), published=moment, updated=moment, categories=(),
        url=url, doi=doi, openalex_id=openalex_id, origins=tuple(sorted(origins - {""})),
    )


# --- klien -----------------------------------------------------------------

def _filter(query: str) -> str:
    subject = query.removeprefix(PREFIX)
    if subject.startswith("search:"):
        phrases = subject.removeprefix("search:").split("|")
        return "title_and_abstract.search:" + "|".join(f'"{p}"' for p in phrases)
    kind = "institutions.lineage" if subject.startswith("I") else "author.id"
    return f"authorships.{kind}:{subject}"


def _with_origin(paper: Paper, query: str) -> Paper:
    """OpenAlex hanya mengirim 100 penulis pertama, jadi yang dicari bisa tidak ikut tercantum."""
    subject = query.removeprefix(PREFIX)
    if subject.startswith("search:"):
        return paper
    return replace(paper, origins=tuple(sorted({*paper.origins, subject})))


class OpenAlex:
    def __init__(self, http: httpx.Client, key: str | None = None, sleep=time.sleep):
        self._http, self._key, self._sleep = http, key, sleep

    def fetch(self, query: str, since: datetime, until: datetime) -> Iterator[list[Paper]]:
        params = {
            "filter": f"{_filter(query)},type:{TYPES},from_publication_date:{since:%Y-%m-%d},"
                      f"to_publication_date:{until:%Y-%m-%d}",
            "sort": "publication_date:desc", "per-page": PAGE_SIZE, "select": FIELDS,
        }
        received = 0
        for page in range(1, MAX_PAGES + 1):
            # Nomor halaman, bukan kursor: kursor ditolak tanpa key.
            body = self._get("works", params | {"page": page})
            try:
                works, total = body["results"], body["meta"]["count"]
                papers = [_with_origin(p, query) for p in map(parse_work, works) if p]
            except (KeyError, TypeError, AttributeError, ValueError) as e:
                raise SourceError(f"Respons OpenAlex tidak bisa dibaca ({type(e).__name__})") from e
            if total > MAX_PAGES * PAGE_SIZE:
                raise SourceError(f"Hasil OpenAlex terlalu banyak ({total} paper, maksimal {MAX_PAGES * PAGE_SIZE})")
            received += len(works)
            if papers:
                yield papers
            if received >= total:
                return
            if not works:
                raise SourceError(f"OpenAlex berhenti di {received} dari {total} hasil")

    def lookup(self, kind: str, q: str) -> list[dict]:
        """Saran nama; `kind` adalah institutions atau authors."""
        body = self._get(f"autocomplete/{kind}", {"q": q}, attempts=1)
        try:
            return [
                {"id": _short(r["id"]), "name": _clean(r["display_name"]),
                 "hint": r.get("hint") or "", "works": r.get("works_count") or 0}
                for r in body["results"]
            ]
        except (KeyError, TypeError, AttributeError) as e:
            raise SourceError("Respons OpenAlex tidak bisa dibaca") from e

    def _get(self, path: str, params: dict, attempts: int = ATTEMPTS):
        if self._key:
            params = params | {"api_key": self._key}
        for attempt in range(attempts):
            wait = 5.0 * 2**attempt
            try:
                r = self._http.get(f"{URL}/{path}", params=params)
                if r.status_code == 200:
                    return r.json()
                error = f"OpenAlex membalas HTTP {r.status_code}"
                if r.status_code in (401, 403):
                    raise SourceError("Key OpenAlex ditolak" if self._key else "OpenAlex menolak permintaan tanpa key")
                if r.status_code == 429:
                    after = r.headers.get("Retry-After", "")
                    wait = float(after) if after.isdigit() else wait
                    if wait > MAX_WAIT:
                        raise SourceError("Jatah harian OpenAlex habis")
            except httpx.HTTPError as e:
                error = f"OpenAlex tidak bisa dihubungi ({type(e).__name__})"
            except ValueError:
                error = "Respons OpenAlex bukan JSON"
            if attempt < attempts - 1:
                self._sleep(wait)
        # Tanpa `from`: pesan httpx bisa memuat URL beserta key.
        raise SourceError(error)


class Sources:
    """Meneruskan kueri ke sumbernya berdasarkan awalan."""

    def __init__(self, arxiv, openalex):
        self._arxiv, self._openalex = arxiv, openalex

    def fetch(self, query: str, since: datetime, until: datetime) -> Iterator[list[Paper]]:
        source = self._openalex if query.startswith(PREFIX) else self._arxiv
        return source.fetch(query, since, until)
