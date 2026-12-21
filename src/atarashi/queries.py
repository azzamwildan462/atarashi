import re

from .models import Category


def build_queries(categories: list[Category]) -> list[str]:
    """Kueri arXiv yang dibutuhkan; kategori yang memantau bidang sama berbagi satu kueri."""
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
