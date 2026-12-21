import re
import unicodedata

from .models import Category, MatchResult, Paper

FULL_SCORE = 6  # jumlah bobot yang bernilai 100


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", folded).split())


def _contains(normalized: str, phrase: str) -> bool:
    return f" {phrase} " in f" {normalized} " or f" {phrase}s " in f" {normalized} "


def has_topic(category: Category) -> bool:
    return bool(category.keywords) or (category.semantic and bool(category.description.strip()))


def in_field(paper: Paper, category: Category) -> bool:
    if not category.arxiv_fields:
        return True
    if not paper.categories:
        return category.journals  # paper di luar arXiv tidak punya bidang
    return bool(set(category.arxiv_fields) & set(paper.categories))


def _origin(paper: Paper, category: Category) -> list[str]:
    """Nama kampus dan penulis yang diikuti kategori ini dan terlibat di paper."""
    followed = (*category.institutions, *category.authors)
    if paper.origins:
        return [e.name for e in followed if e.id in paper.origins]
    # Belum ada data OpenAlex: nama yang persis sama lebih baik daripada terlewat.
    names = {normalize(a) for a in paper.authors}
    return [f"{e.name} (nama sama)" for e in category.authors if normalize(e.name) in names]


def match(paper: Paper, category: Category, z: float | None = None) -> MatchResult | None:
    """Nilai paper; `z` = seberapa jauh kemiripan maknanya di atas rata-rata paper sebidang."""
    if not in_field(paper, category):
        return None
    origin = _origin(paper, category)
    if (category.institutions or category.authors) and not origin:
        return None
    title, abstract = normalize(paper.title), normalize(paper.abstract)
    for text in category.excluded:
        phrase = normalize(text)
        if _contains(title, phrase) or _contains(abstract, phrase):
            return None
    if not has_topic(category):
        return MatchResult(100, tuple(origin))

    total, matched = 0, []
    for keyword in category.keywords:
        phrase = normalize(keyword.text)
        if _contains(title, phrase):
            total += 2 * keyword.weight
        elif _contains(abstract, phrase):
            total += keyword.weight
        else:
            continue
        matched.append(keyword.text)
    by_keyword = min(1, total / FULL_SCORE)
    # z = 2, yaitu sekitar 2-4% paper paling mirip, bernilai setengah.
    by_meaning = min(1, max(0, (z - 1) / 2)) if z is not None and category.semantic else 0
    score = round(100 * (1 - (1 - by_keyword) * (1 - by_meaning)))
    # Tanpa bukti apa pun, ambang 0 tidak boleh meloloskan semuanya.
    if score == 0 or score < category.threshold:
        return None
    return MatchResult(score, (*origin, *matched), round(by_meaning, 2) if by_meaning else None)
