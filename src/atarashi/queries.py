import re
from datetime import timedelta

from .models import Category


ARXIV = (timedelta(minutes=55), timedelta(days=5))
OPENALEX = (timedelta(hours=5, minutes=55), timedelta(days=14))


def schedule(query: str) -> tuple[timedelta, timedelta]:
    """Jarak antarpengecekan, dan berapa jauh ke belakang diulang untuk data yang datang telat."""
    return OPENALEX if query.startswith("openalex:") else ARXIV


def build_queries(categories: list[Category]) -> list[str]:
    """Kueri yang dibutuhkan; kategori yang memantau hal sama berbagi satu kueri."""
    queries = set()
    for c in categories:
        phrases = sorted({_phrase(k.text) for k in c.keywords})
        queries |= {f"openalex:{e.id}" for e in (*c.institutions, *c.authors)}
        if c.institutions and not c.authors:
            continue  # arXiv tidak punya data kampus, jadi hasilnya tidak akan pernah cocok
        if c.arxiv_fields:
            queries |= {f"cat:{field}" for field in c.arxiv_fields}
        elif phrases:
            queries.add(" OR ".join(f'ti:"{p}" OR abs:"{p}"' for p in phrases))
        if c.journals and phrases and not c.authors:
            queries.add(f"openalex:search:{'|'.join(phrases)}")
    return sorted(queries)


def _phrase(text: str) -> str:
    """Buang tanda baca supaya kata kunci tidak bisa mengubah susunan kueri."""
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def label(query: str, names: dict[str, str]) -> str:
    """Nama sumber untuk ditampilkan; `names` memetakan kueri kampus dan penulis ke namanya."""
    if query.startswith("cat:"):
        return f"arXiv {query.removeprefix('cat:')}"
    if query.startswith("openalex:search:"):
        return f"Di luar arXiv: {query.removeprefix('openalex:search:').replace('|', ', ')}"
    if query.startswith("ti:"):
        return f"arXiv: {', '.join(re.findall(r'ti:\"([^\"]*)\"', query))}"
    return names.get(query, query)
