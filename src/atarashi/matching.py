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


def match(paper: Paper, category: Category, z: float | None = None) -> MatchResult | None:
    """Nilai paper; `z` = seberapa jauh kemiripan maknanya di atas rata-rata paper sebidang."""
    if category.arxiv_fields and not set(category.arxiv_fields) & set(paper.categories):
        return None
    title, abstract = normalize(paper.title), normalize(paper.abstract)
    for text in category.excluded:
        phrase = normalize(text)
        if _contains(title, phrase) or _contains(abstract, phrase):
            return None
    if not has_topic(category):
        return MatchResult(100, ())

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
    return MatchResult(score, tuple(matched), round(by_meaning, 2) if by_meaning else None)
