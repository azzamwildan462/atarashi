import re
import unicodedata

from .models import Category, MatchResult, Paper

FULL_SCORE = 6  # jumlah bobot yang bernilai 100


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", folded).split())


def _contains(normalized: str, phrase: str) -> bool:
    return f" {phrase} " in f" {normalized} " or f" {phrase}s " in f" {normalized} "


def match(paper: Paper, category: Category) -> MatchResult | None:
    if category.arxiv_fields and not set(category.arxiv_fields) & set(paper.categories):
        return None
    title, abstract = normalize(paper.title), normalize(paper.abstract)
    for text in category.excluded:
        phrase = normalize(text)
        if _contains(title, phrase) or _contains(abstract, phrase):
            return None
    if not category.keywords:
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
    score = round(100 * min(1, total / FULL_SCORE))
    # Tanpa satu pun kata yang cocok, ambang 0 tidak boleh meloloskan semuanya.
    if not matched or score < category.threshold:
        return None
    return MatchResult(score, tuple(matched))
