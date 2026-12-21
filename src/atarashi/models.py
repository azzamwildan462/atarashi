from dataclasses import dataclass


@dataclass(frozen=True)
class Paper:
    arxiv_id: str | None  # tanpa versi, mis. "2612.01234"
    title: str
    abstract: str
    authors: tuple[str, ...]
    published: str
    updated: str
    categories: tuple[str, ...]
    url: str
    doi: str | None
    openalex_id: str | None = None
    origins: tuple[str, ...] = ()  # ID OpenAlex penulis dan kampus; kosong = belum diketahui


@dataclass(frozen=True)
class Keyword:
    text: str
    weight: int  # 1..5


@dataclass(frozen=True)
class Entity:
    """Kampus (I...) atau penulis (A...) di OpenAlex."""
    id: str
    name: str


@dataclass(frozen=True)
class Category:
    id: int | None
    user_id: int
    name: str
    description: str
    keywords: tuple[Keyword, ...]
    excluded: tuple[str, ...]
    arxiv_fields: tuple[str, ...]
    threshold: int = 50
    active: bool = True
    semantic: bool = True  # cari juga paper yang maknanya mirip
    notify: bool = True    # kabarkan paper baru; tidak memengaruhi pengumpulan
    notify_instant: bool = False  # langsung, bukan menunggu rangkuman harian
    institutions: tuple[Entity, ...] = ()
    authors: tuple[Entity, ...] = ()
    journals: bool = False  # cari kata kunci juga di luar arXiv


@dataclass(frozen=True)
class MatchResult:
    score: int
    matched: tuple[str, ...]
    similarity: float | None = None  # 0..1, None jika makna tidak ikut dinilai
