import re
import time
from collections.abc import Iterator
from datetime import datetime

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .models import Category, Paper

URL = "https://export.arxiv.org/api/query"
PAGE_SIZE = 100
MIN_INTERVAL = 3.0
ATTEMPTS = 3
MAX_WAIT = 300.0
NS = {
    "a": "http://www.w3.org/2005/Atom",
    "o": "http://a9.com/-/spec/opensearch/1.1/",
    "x": "http://arxiv.org/schemas/atom",
}


class SourceError(Exception):
    pass


def parse_feed(xml: bytes) -> tuple[int, list[Paper]]:
    try:
        root = ElementTree.fromstring(xml)
        total = int(root.findtext("o:totalResults", namespaces=NS))
        entries = root.findall("a:entry", NS)
        if any("/api/errors" in _text(e, "a:id") for e in entries):
            raise SourceError(f"arXiv menolak kueri: {_text(entries[0], 'a:summary')[:200]}")
        papers = [_paper(e) for e in entries]
    except (ElementTree.ParseError, DefusedXmlException, TypeError, ValueError) as e:
        raise SourceError(f"Respons arXiv tidak bisa dibaca: {e}") from e
    if total > 0 and not papers:
        raise SourceError(f"arXiv membalas kosong padahal ada {total} hasil")
    return total, papers


def _text(entry, path: str) -> str:
    return " ".join((entry.findtext(path, default="", namespaces=NS)).split())


def _paper(entry) -> Paper:
    arxiv_id = re.sub(r"v\d+$", "", _text(entry, "a:id").partition("/abs/")[2])
    title, published = _text(entry, "a:title"), _text(entry, "a:published")
    if not (arxiv_id and title and published):
        raise ValueError("entry tanpa id, judul, atau tanggal")
    return Paper(
        arxiv_id=arxiv_id,
        title=title,
        abstract=_text(entry, "a:summary"),
        authors=tuple(_text(a, "a:name") for a in entry.findall("a:author", NS)),
        published=published,
        updated=_text(entry, "a:updated") or published,
        categories=tuple(c.get("term", "") for c in entry.findall("a:category", NS)),
        url=f"https://arxiv.org/abs/{arxiv_id}",
        doi=_text(entry, "x:doi") or None,
    )


def build_queries(categories: list[Category]) -> list[str]:
    queries = set()
    for c in categories:
        if c.arxiv_fields:
            queries |= {f"cat:{field}" for field in c.arxiv_fields}
        elif c.keywords:
            phrases = sorted({_phrase(k.text) for k in c.keywords})
            queries.add(" OR ".join(f'ti:"{p}" OR abs:"{p}"' for p in phrases))
    return sorted(queries)


def _phrase(text: str) -> str:
    """Buang tanda baca supaya kata kunci tidak bisa mengubah susunan kueri."""
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


class ArxivClient:
    def __init__(self, http: httpx.Client, sleep=time.sleep, clock=time.monotonic):
        self._http, self._sleep, self._clock = http, sleep, clock
        self._last: float | None = None

    def fetch(self, query: str, since: datetime, until: datetime) -> Iterator[list[Paper]]:
        window = f"[{since:%Y%m%d%H%M} TO {until:%Y%m%d%H%M}]"
        start = expected = 0
        while True:
            total, papers = self._page({
                "search_query": f"({query}) AND submittedDate:{window}",
                "sortBy": "submittedDate", "sortOrder": "descending",
                "start": start, "max_results": PAGE_SIZE,
            })
            if papers:
                yield papers
            expected = max(expected, total)
            start += len(papers)
            if not papers and start < expected:
                raise SourceError(f"arXiv berhenti di {start} dari {expected} hasil")
            if start >= total:
                return

    def _page(self, params: dict) -> tuple[int, list[Paper]]:
        error: Exception | None = None
        for attempt in range(ATTEMPTS):
            self._wait_turn()
            wait = 5.0 * 2**attempt
            try:
                r = self._http.get(URL, params=params)
                if r.status_code == 200:
                    return parse_feed(r.content)
                error = SourceError(f"arXiv membalas HTTP {r.status_code}")
                retry_after = r.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    wait = min(float(retry_after), MAX_WAIT)
            except (httpx.HTTPError, SourceError) as e:
                error = e
            finally:
                self._last = self._clock()
            if attempt < ATTEMPTS - 1:
                self._sleep(wait)
        raise SourceError(str(error) or type(error).__name__) from error

    def _wait_turn(self) -> None:
        if self._last is not None:
            remaining = MIN_INTERVAL - (self._clock() - self._last)
            if remaining > 0:
                self._sleep(remaining)
