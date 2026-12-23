import json
import re
import sqlite3
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta

from . import taxonomy
from .db import transaction
from .matching import normalize
from .models import Category, Entity, Keyword, MatchResult, Paper
from .queries import build_queries, label

STALE_JOB = timedelta(minutes=30)
MAX_CATEGORIES = 30  # per akun, supaya satu putaran worker tetap selesai dalam 30 menit
_PAPER_COLUMNS = (
    "arxiv_id", "openalex_id", "title", "abstract", "authors", "published", "updated",
    "categories", "url", "doi", "origins",
)


class InvalidCategory(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return iso(datetime.now(UTC))


# --- paper ---------------------------------------------------------------

def upsert_paper(
    conn: sqlite3.Connection, p: Paper, fresh_at: str | None = None, seen: str | None = None
) -> tuple[int, bool]:
    """Simpan atau gabungkan paper; hasilnya id dan apakah datanya berubah.

    `fresh_at` diisi jika ia ditemukan pengecekan rutin, bukan isian awal.
    """
    p = replace(p, doi=p.doi and p.doi.lower())
    with transaction(conn):
        same = _same_papers(conn, p)
        if not same:
            marks = ", ".join("?" * (len(_PAPER_COLUMNS) + 2))
            cur = conn.execute(
                f"INSERT INTO papers ({', '.join(_PAPER_COLUMNS)}, first_seen, fresh_at) VALUES ({marks})",
                (*_values(p), seen or now_iso(), fresh_at),
            )
            return cur.lastrowid, True
        (id, old), *others = same
        merged = old
        for other_id, other in others:
            merged = _merge(merged, other)
            _absorb(conn, id, other_id)
        merged = _merge(merged, p)
        if merged == old and not others:
            return id, False
        assignments = ", ".join(f"{c} = ?" for c in _PAPER_COLUMNS)
        conn.execute(f"UPDATE papers SET {assignments} WHERE id = ?", (*_values(merged), id))
        return id, True


def _values(p: Paper) -> tuple:
    return (
        p.arxiv_id, p.openalex_id, p.title, p.abstract, json.dumps(p.authors, ensure_ascii=False),
        p.published, p.updated, json.dumps(p.categories), p.url, p.doi, json.dumps(p.origins),
    )


def _same_papers(conn, p: Paper) -> list[tuple[int, Paper]]:
    """Baris yang merupakan paper yang sama, baris arXiv dulu."""
    rows = conn.execute(
        "SELECT * FROM papers WHERE arxiv_id = ?1 OR openalex_id = ?2 OR doi = ?3"
        " ORDER BY arxiv_id IS NULL, id", (p.arxiv_id, p.openalex_id, p.doi),
    ).fetchall()
    found = [_paper(r) for r in rows if _compatible(r["arxiv_id"], p.arxiv_id)]
    return found or _same_title(conn, p)


def _compatible(a: str | None, b: str | None) -> bool:
    return a is None or b is None or a == b


def _same_title(conn, p: Paper) -> list[tuple[int, Paper]]:
    """Versi jurnal sering tidak bertaut ke arXiv, jadi dicari lewat judul, penulis, dan tahun."""
    title = normalize(p.title)
    if len(title.split()) < 3 or not p.authors:
        return []
    rows = conn.execute(
        "SELECT * FROM papers WHERE id IN (SELECT rowid FROM papers_fts WHERE papers_fts MATCH ? LIMIT 20)"
        " ORDER BY arxiv_id IS NULL, id", (f'title : "{title}"',),
    ).fetchall()

    def key(x: Paper):
        return normalize(x.title), normalize(x.authors[0]).split()[-1:] if x.authors else None

    return [
        (id, old) for id, old in map(_paper, rows)
        if key(old) == key(p) and _compatible(old.arxiv_id, p.arxiv_id)
        and abs(int(old.published[:4]) - int(p.published[:4])) <= 1
    ][:1]


def _merge(old: Paper, new: Paper) -> Paper:
    """Data arXiv menang; `categories` terisi berarti datanya dari arXiv."""
    if new.categories:
        base = new
    elif old.categories or (old.openalex_id and new.openalex_id and old.openalex_id != new.openalex_id):
        base = old  # versi lain dari karya yang sama di OpenAlex tidak boleh saling menimpa
    else:
        base = new
    arxiv_id = old.arxiv_id or new.arxiv_id
    return replace(
        base, arxiv_id=arxiv_id, openalex_id=old.openalex_id or new.openalex_id,
        doi=(new.doi or old.doi) if base is new else (old.doi or new.doi),
        url=f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else base.url,
        origins=tuple(sorted({*old.origins, *new.origins})),
    )


def _absorb(conn, id: int, other_id: int) -> None:
    """Pindahkan milik pengguna dari baris dobel, lalu hapus baris itu."""
    conn.execute(
        "INSERT INTO paper_states SELECT user_id, ?, read, saved FROM paper_states WHERE paper_id = ?"
        " ON CONFLICT DO UPDATE SET read = max(read, excluded.read), saved = max(saved, excluded.saved)",
        (id, other_id),
    )
    for table in ("matches", "notifications", "feedback"):
        conn.execute(f"UPDATE OR IGNORE {table} SET paper_id = ? WHERE paper_id = ?", (id, other_id))
    conn.execute("DELETE FROM papers WHERE id = ?", (other_id,))


def mark_fresh(conn, paper_id: int, moment: str, last_check: str) -> None:
    """Paper dari isian awal kategori lain tetap baru bagi kueri yang belum pernah melihatnya."""
    conn.execute(
        "UPDATE papers SET fresh_at = ? WHERE id = ? AND fresh_at IS NULL AND first_seen > ?",
        (moment, paper_id, last_check),
    )


def _paper(r: sqlite3.Row) -> tuple[int, Paper]:
    return r["id"], Paper(
        r["arxiv_id"], r["title"], r["abstract"], tuple(json.loads(r["authors"])),
        r["published"], r["updated"], tuple(json.loads(r["categories"])), r["url"], r["doi"],
        r["openalex_id"], tuple(json.loads(r["origins"])),
    )


def iter_papers(conn: sqlite3.Connection, batch: int = 200, since: str = ""):
    """Paper lokal sebagai daftar (id, Paper) per kelompok, supaya RAM tetap kecil."""
    last = 0
    while rows := conn.execute(
        "SELECT * FROM papers WHERE id > ? AND published >= ? ORDER BY id LIMIT ?", (last, since, batch)
    ).fetchall():
        yield [_paper(r) for r in rows]
        last = rows[-1]["id"]


def set_state(
    conn, user_id: int, paper_id: int, *, read: bool | None = None, saved: bool | None = None
) -> None:
    conn.execute(
        "INSERT INTO paper_states VALUES (?1, ?2, COALESCE(?3, 0), COALESCE(?4, 0))"
        " ON CONFLICT DO UPDATE SET read = COALESCE(?3, read), saved = COALESCE(?4, saved)",
        (user_id, paper_id, read, saved),
    )


def mark_all_read(
    conn, user_id: int, category_id: int | None, state: str, q: str, up_to: int
) -> None:
    """Tandai dibaca semua paper pada daftar yang sama, sampai id `up_to`."""
    source, args = _paper_filter(user_id, category_id, state, q)
    conn.execute(
        f"INSERT INTO paper_states SELECT ?, p.id, 1, 0 {source} AND p.id <= ?"
        " ON CONFLICT DO UPDATE SET read = 1",
        (user_id, *args, up_to),
    )


def newest_paper_id(conn) -> int:
    return conn.execute("SELECT COALESCE(max(id), 0) FROM papers").fetchone()[0]


_OWN_MATCH = (
    "SELECT m.paper_id FROM matches m JOIN categories c ON c.id = m.category_id WHERE c.user_id = ?"
)
_STATE_COLUMNS = "p.*, COALESCE(s.read, 0) AS read, COALESCE(s.saved, 0) AS saved"


def _paper_filter(user_id: int, category_id, state: str, q: str) -> tuple[str, list]:
    """FROM dan WHERE untuk paper yang boleh dilihat akun ini."""
    where, args = [], [user_id]
    if state != "saved" or category_id is not None:
        own, own_args = _OWN_MATCH, [user_id]
        if category_id is not None:
            own, own_args = own + " AND c.id = ?", [user_id, category_id]
        where.append(f"p.id IN ({own})")
        args += own_args
    if state == "unread":
        where.append("COALESCE(s.read, 0) = 0")
    elif state == "read":
        where.append("s.read = 1")
    elif state == "saved":
        where.append("s.saved = 1")
    elif state != "all":
        raise ValueError(f"state tidak dikenal: {state}")
    words = re.findall(r"\w+", q)
    if words:
        where.append("p.id IN (SELECT rowid FROM papers_fts WHERE papers_fts MATCH ?)")
        args.append(" ".join(f'"{w}"' for w in words) + "*")
    joined = "FROM papers p LEFT JOIN paper_states s ON s.paper_id = p.id AND s.user_id = ?"
    return f"{joined} WHERE {' AND '.join(where)}", args


def get_paper(conn, user_id: int, paper_id: int) -> dict | None:
    """Paper yang cocok dengan kategori akun ini atau disimpannya."""
    rows = conn.execute(
        f"SELECT {_STATE_COLUMNS} FROM papers p"
        " LEFT JOIN paper_states s ON s.paper_id = p.id AND s.user_id = ?"
        f" WHERE p.id = ? AND (s.saved = 1 OR p.id IN ({_OWN_MATCH}))",
        (user_id, paper_id, user_id),
    ).fetchall()
    return _paper_dicts(conn, user_id, rows)[0] if rows else None


def list_papers(
    conn, user_id: int, category_id: int | None = None, state: str = "all", q: str = "",
    cursor: str | None = None, limit: int = 30,
) -> tuple[list[dict], str | None]:
    source, args = _paper_filter(user_id, category_id, state, q)
    if cursor is not None:
        published, sep, last_id = cursor.rpartition("|")
        if not sep or not last_id.isascii() or not last_id.isdigit():
            raise ValueError("cursor tidak valid")
        source += " AND (p.published, p.id) < (?, ?)"
        args += [published, min(int(last_id), 2**63 - 1)]
    rows = conn.execute(
        f"SELECT {_STATE_COLUMNS} {source} ORDER BY p.published DESC, p.id DESC LIMIT ?",
        (*args, limit + 1),
    ).fetchall()
    more, rows = len(rows) > limit, rows[:limit]
    next_cursor = f"{rows[-1]['published']}|{rows[-1]['id']}" if more else None
    return _paper_dicts(conn, user_id, rows), next_cursor


def page_papers(
    conn, user_id: int, category_id: int | None = None, state: str = "all", q: str = "",
    page: int = 1, per: int = 10,
) -> tuple[list[dict], int]:
    """Satu halaman bernomor untuk web, dan jumlah seluruh paper yang cocok dengan filternya."""
    source, args = _paper_filter(user_id, category_id, state, q)
    total = conn.execute(f"SELECT count(*) {source}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT {_STATE_COLUMNS} {source} ORDER BY p.published DESC, p.id DESC LIMIT ? OFFSET ?",
        (*args, per, (page - 1) * per),
    ).fetchall()
    return _paper_dicts(conn, user_id, rows), total


def _paper_dicts(conn, user_id: int, rows) -> list[dict]:
    papers = []
    for r in rows:
        d = dict(r)
        del d["origins"]
        d.update(
            authors=json.loads(r["authors"]), categories=json.loads(r["categories"]),
            read=bool(r["read"]), saved=bool(r["saved"]), matches=[],
        )
        papers.append(d)
    by_id = {d["id"]: d for d in papers}
    marks = ", ".join("?" * len(by_id))
    for m in conn.execute(
        "SELECT m.*, c.name, f.relevant, c.semantic AND (trim(c.description) <> '' OR EXISTS ("
        "SELECT 1 FROM category_rules r WHERE r.category_id = c.id AND r.kind = 'keyword')) AS can_rate"
        " FROM matches m JOIN categories c ON c.id = m.category_id"
        " LEFT JOIN feedback f ON f.category_id = m.category_id AND f.paper_id = m.paper_id"
        f" WHERE c.user_id = ? AND m.paper_id IN ({marks}) ORDER BY m.score DESC, c.name",
        (user_id, *by_id),
    ):
        by_id[m["paper_id"]]["matches"].append({
            "category_id": m["category_id"], "name": m["name"],
            "score": m["score"], "matched": json.loads(m["matched"]), "similarity": m["similarity"],
            "feedback": None if m["relevant"] is None else bool(m["relevant"]),
            "can_rate": bool(m["can_rate"]),
        })
    return papers


def set_feedback(conn, category_id: int, paper_id: int, relevant: bool | None) -> None:
    """Nilai untuk satu kategori; dipakai worker pada pengecekan berikutnya."""
    if relevant is None:
        conn.execute(
            "DELETE FROM feedback WHERE category_id = ? AND paper_id = ?", (category_id, paper_id)
        )
        return
    conn.execute(
        "INSERT INTO feedback VALUES (?1, ?2, ?3) ON CONFLICT DO UPDATE SET relevant = ?3",
        (category_id, paper_id, relevant),
    )


def feedback_vectors(conn, category_id: int) -> list[tuple[int, bool, bytes]]:
    return [(r[0], bool(r[1]), r[2]) for r in conn.execute(
        "SELECT f.paper_id, f.relevant, e.vector FROM feedback f"
        " JOIN embeddings e ON e.paper_id = f.paper_id WHERE f.category_id = ? ORDER BY f.paper_id",
        (category_id,),
    )]


def purge_unmatched(conn, days: int = 90) -> int:
    return conn.execute(
        "DELETE FROM papers WHERE first_seen < ?"
        " AND id NOT IN (SELECT paper_id FROM paper_states WHERE saved = 1)"
        " AND id NOT IN (SELECT paper_id FROM matches)"
        " AND id NOT IN (SELECT paper_id FROM feedback)",
        (iso(datetime.now(UTC) - timedelta(days=days)),),
    ).rowcount


# --- kategori ------------------------------------------------------------

def _validate(c: Category) -> None:
    def has_word(text: str) -> bool:
        return any(ch.isalnum() for ch in text)

    if not c.name.strip() or len(c.name) > 80:
        raise InvalidCategory("name", "Nama wajib diisi, maksimal 80 karakter")
    if len(c.description) > 2000:
        raise InvalidCategory("description", "Deskripsi maksimal 2000 karakter")
    if not (c.keywords or c.arxiv_fields or c.institutions or c.authors):
        raise InvalidCategory("keywords", "Isi minimal satu kata kunci, bidang arXiv, kampus, atau penulis")
    for field, letter, entities in (("institutions", "I", c.institutions), ("authors", "A", c.authors)):
        if len(entities) > 20:
            raise InvalidCategory(field, "Maksimal 20 kampus dan 20 penulis per kategori")
        for e in entities:
            if not re.fullmatch(rf"{letter}[0-9]{{1,15}}", e.id) or not e.name.strip() or len(e.name) > 200:
                raise InvalidCategory(field, "Pilih kampus dan penulis dari hasil pencarian")
    for k in c.keywords:
        if not has_word(k.text) or len(k.text) > 100:
            raise InvalidCategory("keywords", f"Kata kunci tidak valid: {k.text!r}")
        if not 1 <= k.weight <= 5:
            raise InvalidCategory("keywords", f"Bobot {k.text!r} harus 1 sampai 5")
    for text in c.excluded:
        if not has_word(text) or len(text) > 100:
            raise InvalidCategory("excluded", f"Kata pengecualian tidak valid: {text!r}")
    for field in c.arxiv_fields:
        if taxonomy.canonical(field) is None:
            message = f"Bidang arXiv tidak dikenal: {field!r}"
            if options := taxonomy.within(field):
                message += f". Pilih yang lengkap: {', '.join(options)}"
            raise InvalidCategory("arxiv_fields", message)
    if not 0 <= c.threshold <= 100:
        raise InvalidCategory("threshold", "Ambang harus 0 sampai 100")


def _cleaned(c: Category) -> Category:
    _validate(c)
    # Pencocokan membedakan huruf besar, jadi "cs.ro" disimpan sebagai "cs.RO".
    return replace(
        c, arxiv_fields=tuple(dict.fromkeys(map(taxonomy.canonical, c.arxiv_fields))),
        institutions=tuple({e.id: e for e in c.institutions}.values()),
        authors=tuple({e.id: e for e in c.authors}.values()),
    )


def save_category(conn, c: Category) -> int:
    c = _cleaned(c)
    values = (c.name.strip(), c.description, c.threshold, c.active, c.semantic, c.notify_instant,
              c.journals, c.notify, now_iso())
    try:
        with transaction(conn):
            if c.id is None:
                count = conn.execute(
                    "SELECT count(*) FROM categories WHERE user_id = ?", (c.user_id,)
                ).fetchone()[0]
                if count >= MAX_CATEGORIES:
                    raise InvalidCategory("name", f"Maksimal {MAX_CATEGORIES} kategori per akun")
                cid = conn.execute(
                    "INSERT INTO categories (name, description, threshold, active, semantic,"
                    " notify_instant, journals, notify_since, user_id)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, iif(?, ?, NULL), ?)", (*values, c.user_id),
                ).lastrowid
            else:
                cid = c.id
                conn.execute(
                    "UPDATE categories SET name = ?, description = ?, threshold = ?, active = ?,"
                    " semantic = ?, notify_instant = ?, journals = ?,"
                    " notify_since = iif(?, COALESCE(notify_since, ?), NULL)"
                    " WHERE id = ? AND user_id = ?", (*values, cid, c.user_id),
                )
                conn.execute("DELETE FROM category_rules WHERE category_id = ?", (cid,))
            rules = [("keyword", k.text, k.weight, None) for k in c.keywords]
            rules += [("excluded", text, None, None) for text in c.excluded]
            rules += [("arxiv_field", field, None, None) for field in c.arxiv_fields]
            rules += [("institution", e.id, None, e.name.strip()) for e in c.institutions]
            rules += [("author", e.id, None, e.name.strip()) for e in c.authors]
            conn.executemany(
                "INSERT INTO category_rules (category_id, kind, value, weight, label) VALUES (?, ?, ?, ?, ?)",
                [(cid, *rule) for rule in rules],
            )
            return cid
    except sqlite3.IntegrityError as e:
        if "categories.name" in str(e):
            raise InvalidCategory("name", "Nama kategori sudah dipakai") from e
        raise


def list_categories(
    conn, user_id: int | None = None, active_only: bool = False
) -> list[Category]:
    """Kategori satu akun, atau semua akun untuk worker jika `user_id` kosong."""
    rules: dict[int, list] = {}
    for r in conn.execute("SELECT * FROM category_rules ORDER BY id"):
        rules.setdefault(r["category_id"], []).append(r)

    def values(cid, kind):
        return [r for r in rules.get(cid, []) if r["kind"] == kind]

    return [
        Category(
            id=c["id"], user_id=c["user_id"], name=c["name"], description=c["description"],
            keywords=tuple(Keyword(r["value"], r["weight"]) for r in values(c["id"], "keyword")),
            excluded=tuple(r["value"] for r in values(c["id"], "excluded")),
            arxiv_fields=tuple(r["value"] for r in values(c["id"], "arxiv_field")),
            threshold=c["threshold"], active=bool(c["active"]), semantic=bool(c["semantic"]),
            notify=c["notify_since"] is not None, notify_instant=bool(c["notify_instant"]),
            institutions=tuple(Entity(r["value"], r["label"]) for r in values(c["id"], "institution")),
            authors=tuple(Entity(r["value"], r["label"]) for r in values(c["id"], "author")),
            journals=bool(c["journals"]),
        )
        for c in conn.execute(
            "SELECT c.* FROM categories c JOIN users u ON u.id = c.user_id"
            " WHERE (?1 IS NULL OR c.user_id = ?1) AND (NOT ?2 OR (c.active AND u.active))"
            " ORDER BY c.name, c.id",
            (user_id, active_only),
        )
    ]


def get_category(conn, id: int, user_id: int | None = None) -> Category | None:
    return next((c for c in list_categories(conn, user_id) if c.id == id), None)


def delete_category(conn, id: int) -> None:
    conn.execute("DELETE FROM categories WHERE id = ?", (id,))


def set_notify(conn, user_id: int, id: int, on: bool) -> None:
    conn.execute(
        "UPDATE categories SET notify_since = iif(?, COALESCE(notify_since, ?), NULL)"
        " WHERE id = ? AND user_id = ?",
        (on, now_iso(), id, user_id),
    )


def set_match(conn, paper_id: int, category_id: int, m: MatchResult | None) -> None:
    if m is None:
        conn.execute(
            "DELETE FROM matches WHERE paper_id = ? AND category_id = ?", (paper_id, category_id)
        )
    else:
        conn.execute(
            "INSERT INTO matches VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET"
            " score = excluded.score, matched = excluded.matched, similarity = excluded.similarity",
            (paper_id, category_id, m.score, json.dumps(m.matched, ensure_ascii=False), m.similarity),
        )


# --- job -----------------------------------------------------------------

def enqueue(conn, kind: str, category_id: int | None = None) -> int:
    with transaction(conn):
        same = conn.execute(
            "SELECT id FROM jobs WHERE status = 'queued' AND kind = ? AND category_id IS ?",
            (kind, category_id),
        ).fetchone()
        if same:
            return same["id"]
        return conn.execute(
            "INSERT INTO jobs (kind, category_id, created_at) VALUES (?, ?, ?)",
            (kind, category_id, now_iso()),
        ).lastrowid


def enqueue_preview(conn, c: Category) -> int:
    """Antrekan uji filter yang belum disimpan; menggantikan uji akun ini yang masih menunggu."""
    c = _cleaned(replace(c, name=c.name.strip() or "Uji"))
    with transaction(conn):
        conn.execute(
            "DELETE FROM jobs WHERE kind = 'preview' AND status = 'queued' AND user_id = ?",
            (c.user_id,),
        )
        return conn.execute(
            "INSERT INTO jobs (kind, user_id, payload, created_at) VALUES ('preview', ?, ?, ?)",
            (c.user_id, json.dumps(asdict(c)), now_iso()),
        ).lastrowid


def preview_category(payload: str) -> Category:
    d = json.loads(payload)
    d["keywords"] = tuple(Keyword(**k) for k in d["keywords"])
    for kind in ("institutions", "authors"):
        d[kind] = tuple(Entity(**e) for e in d[kind])
    return Category(**{**d, "excluded": tuple(d["excluded"]), "arxiv_fields": tuple(d["arxiv_fields"])})


def next_job(conn) -> dict | None:
    with transaction(conn):
        conn.execute(
            "UPDATE jobs SET status = 'queued' WHERE status = 'running' AND started_at < ?",
            (iso(datetime.now(UTC) - STALE_JOB),),
        )
        row = conn.execute(
            "UPDATE jobs SET status = 'running', started_at = ? WHERE id ="
            " (SELECT min(id) FROM jobs WHERE status = 'queued') RETURNING *",
            (now_iso(),),
        ).fetchall()
        return dict(row[0]) if row else None


def requeue_running(conn) -> None:
    conn.execute("UPDATE jobs SET status = 'queued' WHERE status = 'running'")


def finish_job(conn, id: int, error: str | None = None, result: str | None = None) -> None:
    conn.execute(
        "UPDATE jobs SET status = ?, error = ?, result = ?, finished_at = ? WHERE id = ?",
        ("failed" if error else "done", error, result, now_iso(), id),
    )


_OWN_JOB = (
    "(user_id = ? OR category_id IN (SELECT id FROM categories WHERE user_id = ?)"
    " OR (user_id IS NULL AND category_id IS NULL))"
)


def get_job(conn, id: int, user_id: int | None = None) -> dict | None:
    """Satu pekerjaan; dengan `user_id`, hanya pengecekan umum atau kategori akun itu."""
    row = conn.execute(
        f"SELECT * FROM jobs WHERE id = ? AND (? IS NULL OR {_OWN_JOB})", (id, user_id, user_id, user_id)
    ).fetchone()
    return {k: row[k] for k in row.keys() if k != "payload"} if row else None


# --- sumber dan riwayat proses -------------------------------------------

def source_states(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM source_state ORDER BY query")]


def mark_source_ok(conn, query: str, moment: str) -> None:
    conn.execute("DELETE FROM source_alerts WHERE query = ?", (query,))
    conn.execute(
        "INSERT INTO source_state (query, watermark, last_success) VALUES (?1, ?2, ?2)"
        " ON CONFLICT DO UPDATE SET watermark = ?2, last_success = ?2,"
        " failing_since = NULL, error = NULL",
        (query, moment),
    )


def mark_source_failed(conn, query: str, moment: str, error: str) -> None:
    conn.execute(
        "INSERT INTO source_state (query, failing_since, error) VALUES (?1, ?2, ?3)"
        " ON CONFLICT DO UPDATE SET failing_since = COALESCE(failing_since, ?2), error = ?3",
        (query, moment, error),
    )


def keep_source_states(conn, queries: list[str]) -> None:
    conn.execute(
        "DELETE FROM source_state WHERE query NOT IN (SELECT value FROM json_each(?))",
        (json.dumps(queries),),
    )


def start_run(conn) -> int:
    conn.execute(
        "DELETE FROM jobs WHERE finished_at < ?", (iso(datetime.now(UTC) - timedelta(days=7)),)
    )
    conn.execute("DELETE FROM runs WHERE id <= (SELECT max(id) FROM runs) - 500")
    return conn.execute("INSERT INTO runs (started_at) VALUES (?)", (now_iso(),)).lastrowid


def finish_run(conn, id: int, new_papers: int, error: str | None) -> None:
    conn.execute(
        "UPDATE runs SET finished_at = ?, ok = ?, new_papers = ?, error = ? WHERE id = ?",
        (now_iso(), error is None, new_papers, error, id),
    )


def list_runs(conn, limit: int = 50) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))]


def get_setting(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO settings VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value",
            (key, value),
        )


# --- embedding ------------------------------------------------------------

def unembedded(conn, limit: int) -> list[tuple[int, Paper]]:
    """Paper tanpa embedding, terbaru dulu."""
    return [_paper(r) for r in conn.execute(
        "SELECT * FROM papers WHERE id NOT IN (SELECT paper_id FROM embeddings)"
        " ORDER BY published DESC, id DESC LIMIT ?", (limit,)
    )]


def save_embeddings(conn, vectors: dict[int, bytes]) -> None:
    conn.executemany("INSERT OR REPLACE INTO embeddings VALUES (?, ?)", vectors.items())


def get_embeddings(conn, paper_ids: list[int]) -> dict[int, bytes]:
    return dict(map(tuple, conn.execute(
        "SELECT * FROM embeddings WHERE paper_id IN (SELECT value FROM json_each(?))",
        (json.dumps(paper_ids),),
    )))


_SAME_FIELD = (
    "FROM embeddings e JOIN papers p ON p.id = e.paper_id WHERE ?1 = '[]' OR EXISTS ("
    "SELECT 1 FROM json_each(p.categories) f WHERE f.value IN (SELECT value FROM json_each(?1)))"
)


def corpus_size(conn, fields: tuple[str, ...]) -> int:
    return conn.execute(f"SELECT count(*) {_SAME_FIELD}", (json.dumps(fields),)).fetchone()[0]


def corpus_vectors(conn, fields: tuple[str, ...], limit: int = 3000) -> list[bytes]:
    rows = conn.execute(
        f"SELECT e.vector {_SAME_FIELD} ORDER BY p.id DESC LIMIT ?2", (json.dumps(fields), limit)
    )
    return [r[0] for r in rows]


def get_profile(conn, category_id: int | None) -> dict | None:
    row = conn.execute(
        "SELECT * FROM category_profiles WHERE category_id = ?", (category_id,)
    ).fetchone()
    return dict(row) if row else None


def save_profile(conn, category_id: int, p: dict) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO category_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (category_id, p["source"], p["topic"], p["feedback"], p["vector"], p["mean"], p["std"], p["corpus"]),
    )


def _stale(source: dict, now: datetime | None = None) -> bool:
    cutoff = iso((now or datetime.now(UTC)) - timedelta(hours=24))
    return (source["last_success"] or source["failing_since"]) < cutoff


def status(conn, user_id: int) -> dict:
    """Keadaan untuk satu akun; `stale` berarti sumbernya tanpa sukses lebih dari 24 jam."""
    # Kueri memuat kata kunci, jadi kueri akun lain tidak boleh ikut tampil.
    categories = list_categories(conn, user_id, active_only=True)
    names = {f"openalex:{e.id}": e.name for c in categories for e in (*c.institutions, *c.authors)}
    queries = set(build_queries(categories))
    sources = [
        s | {"label": label(s["query"], names)}
        for s in source_states(conn) if s["query"] in queries
    ]
    last = conn.execute(
        "SELECT * FROM runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return {
        "last_check": last["finished_at"] if last else None,
        "sources": sources,
        "stale": any(map(_stale, sources)),
        "pending_jobs": conn.execute(
            f"SELECT count(*) FROM jobs WHERE status IN ('queued', 'running') AND kind <> 'preview' AND {_OWN_JOB}",
            (user_id, user_id),
        ).fetchone()[0],
        "semantic_error": get_setting(conn, "semantic_error"),
        "embedding_pending": conn.execute(
            "SELECT (SELECT count(*) FROM papers) - (SELECT count(*) FROM embeddings)"
        ).fetchone()[0],
    }


def stale_queries(conn, user_id: int, now: datetime | None = None) -> list[str]:
    """Kueri bermasalah milik kategori akun ini yang notifikasinya menyala."""
    wanted = [c for c in list_categories(conn, user_id, active_only=True) if c.notify]
    queries = set(build_queries(wanted))
    return [s["query"] for s in source_states(conn) if s["query"] in queries and _stale(s, now)]


def stale_source_count(conn) -> int:
    return sum(map(_stale, source_states(conn)))


def unread_counts(conn, user_id: int) -> tuple[int, dict[int, int]]:
    """Jumlah paper belum dibaca: total tanpa dobel, dan per kategori."""
    unread = (
        "FROM matches m JOIN categories c ON c.id = m.category_id"
        " LEFT JOIN paper_states s ON s.paper_id = m.paper_id AND s.user_id = c.user_id"
        " WHERE c.user_id = ? AND COALESCE(s.read, 0) = 0"
    )
    total = conn.execute(f"SELECT count(DISTINCT m.paper_id) {unread}", (user_id,)).fetchone()[0]
    rows = conn.execute(f"SELECT m.category_id, count(*) {unread} GROUP BY 1", (user_id,))
    return total, {r[0]: r[1] for r in rows}
