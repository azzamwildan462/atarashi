import fcntl
import hashlib
import json
import logging
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from . import store
from .arxiv import SourceError
from .db import transaction
from .embedder import MODEL_NAME, EmbedderUnavailable
from .matching import has_topic, in_field, match
from .models import Category, Paper
from .queries import build_queries, schedule
from .store import iso

MAX_WINDOW = timedelta(days=30)
EMBED_BATCH = 32
EMBED_BUDGET = 15 * 60  # detik per putaran; sisanya dilanjutkan putaran berikutnya
MIN_CORPUS = 50         # paper pembanding sebelum kemiripan makna bisa dinilai
CORPUS_GROWTH = 1.5
# Paling baik di simulasi: 6 topik pada 1.000 paper cs.RO, 1 sampai 10 penilaian.
LIKED, DISLIKED = 1.0, 0.5

log = logging.getLogger("atarashi.worker")


def run_once(
    conn: sqlite3.Connection, client, now: datetime, lock_path: Path, embedder=None, notifier=None
) -> int:
    """`notifier(conn, now)` dipanggil setelah paper dinilai, di dalam lock agar tidak terkirim dobel."""
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("worker lain sedang berjalan")
            return 0
        # Lock sudah didapat, jadi job "running" pasti milik worker yang mati.
        store.requeue_running(conn)
        return _Run(conn, client, now, embedder, notifier).execute()


class _Run:
    def __init__(self, conn, client, now: datetime, embedder, notifier):
        self.conn, self.client, self.now, self.embedder = conn, client, now, embedder
        self.notifier = notifier
        self.changed = 0
        self.errors: list[str] = []
        self.attempted: set[str] = set()

    def execute(self) -> int:
        run_id = store.start_run(self.conn)
        try:
            store.keep_source_states(self.conn, self._active_queries())
            self._drain_jobs()
            due = [q for q in self._active_queries() if q not in self.attempted and self._due(q)]
            self._fetch(due)
            self._drain_jobs()
            self._score_meaning()
            self._drain_jobs()
            store.purge_unmatched(self.conn)
            if self.notifier:
                self.notifier(self.conn, self.now)
        except Exception as e:
            store.finish_run(self.conn, run_id, self.changed, f"{type(e).__name__}: {e}")
            raise
        store.finish_run(self.conn, run_id, self.changed, "; ".join(self.errors) or None)
        return 1 if self.errors else 0

    def _active_queries(self) -> list[str]:
        return build_queries(store.list_categories(self.conn, active_only=True))

    def _state(self, query: str) -> dict:
        return next((s for s in store.source_states(self.conn) if s["query"] == query), {})

    def _due(self, query: str) -> bool:
        last = self._state(query).get("last_success")
        return last is None or last <= iso(self.now - schedule(query)[0])

    def _drain_jobs(self) -> None:
        while job := store.next_job(self.conn):
            errors, result = [], None
            try:
                if job["kind"] == "run_now":
                    errors = self._fetch(self._active_queries())
                elif job["kind"] == "preview":
                    result = json.dumps(self._preview(store.preview_category(job["payload"])))
                else:
                    errors = self._refresh_category(job["category_id"])
            except Exception as e:
                store.finish_job(self.conn, job["id"], error=f"{type(e).__name__}: {e}")
                raise
            store.finish_job(self.conn, job["id"], error="; ".join(errors) or None, result=result)

    def _refresh_category(self, category_id: int) -> list[str]:
        category = store.get_category(self.conn, category_id)
        if category is None:
            return []
        errors = []
        if category in store.list_categories(self.conn, active_only=True):
            # Kueri yang sudah pernah sukses punya paper 30 hari terakhir di database lokal.
            unseen = [q for q in build_queries([category]) if not self._state(q).get("watermark")]
            errors = self._fetch(unseen)
        self._update_profile(category)
        self._rematch(category_id)
        return errors

    def _rematch(self, category_id: int) -> None:
        for batch in store.iter_papers(self.conn):
            with transaction(self.conn):
                category = store.get_category(self.conn, category_id)
                if category is None:
                    return
                self._save_matches(batch, [category])

    def _save_matches(self, papers: list[tuple[int, Paper]], categories: list[Category]) -> None:
        vectors = store.get_embeddings(self.conn, [i for i, _ in papers])
        for c in categories:
            z = _z_scores(vectors, self._current_profile(c))
            for paper_id, paper in papers:
                store.set_match(self.conn, paper_id, c.id, match(paper, c, z.get(paper_id)))

    # --- makna -------------------------------------------------------------

    def _embed(self, texts: list[str]) -> np.ndarray | None:
        """None jika model tidak bisa dipakai; sisa putaran ini memakai kata kunci saja."""
        if self.embedder is None:
            return None
        try:
            vectors = self.embedder.embed(texts)
        except EmbedderUnavailable as e:
            log.warning("mode hemat: %s", e)
            store.set_setting(self.conn, "semantic_error", str(e))
            self.embedder = None
            return None
        store.set_setting(self.conn, "semantic_error", None)
        return vectors

    def _score_meaning(self) -> None:
        def wanted() -> list[Category]:
            active = store.list_categories(self.conn, active_only=True)
            return [c for c in active if c.semantic and has_topic(c)]

        if self.embedder is None or not wanted():
            return
        started = time.monotonic()
        while batch := store.unembedded(self.conn, EMBED_BATCH):
            vectors = self._embed([f"{p.title}. {p.abstract}" for _, p in batch])
            if vectors is None:
                return
            with transaction(self.conn):
                store.save_embeddings(
                    self.conn, {i: _pack(v) for (i, _), v in zip(batch, vectors, strict=True)}
                )
                self._save_matches(batch, wanted())
            self._drain_jobs()  # "Uji" dari web tidak perlu menunggu semua paper selesai
            if time.monotonic() - started >= EMBED_BUDGET:
                break
        for category in wanted():
            if self._update_profile(category):
                self._rematch(category.id)

    def _current_profile(self, category: Category) -> dict | None:
        profile = store.get_profile(self.conn, category.id)
        return profile if profile and profile["source"] == _source(category) else None

    def _update_profile(self, category: Category) -> bool:
        """True jika profil baru dihitung, sehingga paper lama perlu dinilai ulang."""
        if not category.semantic or not has_topic(category):
            return False
        old = self._current_profile(category)
        size = store.corpus_size(self.conn, category.arxiv_fields)
        rated = store.feedback_vectors(self.conn, category.id)
        same_feedback = old and old["feedback"] == _fingerprint(rated)
        if same_feedback and size < old["corpus"] * CORPUS_GROWTH:
            return False
        profile = self._build_profile(category, size, old and old["topic"], rated)
        if profile is None:
            return False
        with transaction(self.conn):
            if store.get_category(self.conn, category.id) != category:
                return False  # diubah atau dihapus dari web; job berikutnya yang mengurus
            store.save_profile(self.conn, category.id, profile)
        return True

    def _build_profile(
        self, category: Category, size: int, topic: bytes | None = None, rated=()
    ) -> dict | None:
        if size < MIN_CORPUS:
            return None
        if topic is None:
            parts = self._embed(_topic_texts(category))
            if parts is None:
                return None
            topic = _pack(_unit(parts.mean(axis=0)))
        vector = _pack(_shift(_unpack([topic])[0], rated))
        others = _unpack(store.corpus_vectors(self.conn, category.arxiv_fields))
        scores = others @ _unpack([vector])[0]
        return {
            "source": _source(category), "topic": topic, "feedback": _fingerprint(rated), "vector": vector, "corpus": size,
            "mean": float(scores.mean()), "std": max(float(scores.std()), 1e-3),
        }

    def _preview(self, category: Category) -> dict:
        profile = None
        if category.semantic and has_topic(category):
            size = store.corpus_size(self.conn, category.arxiv_fields)
            profile = self._build_profile(category, size)
        since, found, checked, oldest = iso(self.now - MAX_WINDOW), [], 0, iso(self.now)
        for batch in store.iter_papers(self.conn, since=since):
            z = _z_scores(store.get_embeddings(self.conn, [i for i, _ in batch]), profile)
            for paper_id, paper in batch:
                if not in_field(paper, category):
                    continue
                checked, oldest = checked + 1, min(oldest, paper.published)
                if result := match(paper, category, z.get(paper_id)):
                    found.append((paper.published, paper.title, result))
        days = max(1, (self.now - datetime.fromisoformat(oldest)).days)
        found.sort(key=lambda f: f[0], reverse=True)
        return {
            "count": len(found), "checked": checked, "per_day": round(len(found) / days, 1),
            "semantic": profile is not None,
            "unfetched": any(not self._state(q).get("watermark") for q in build_queries([category])),
            "papers": [
                {"title": title, "score": m.score, "matched": m.matched, "similarity": m.similarity}
                for _, title, m in found[:15]
            ],
        }

    # --- unduhan -------------------------------------------------------------

    def _fetch(self, queries: list[str]) -> list[str]:
        errors = []
        for query in queries:
            self.attempted.add(query)
            since = self.now - MAX_WINDOW
            watermark = self._state(query).get("watermark")
            if watermark:
                seen = datetime.strptime(watermark, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                since = max(since, seen - schedule(query)[1])
            try:
                for page in self.client.fetch(query, since, self.now):
                    self._save_page(page, watermark)
            except SourceError as e:
                log.warning("%s gagal: %s", query, e)
                store.mark_source_failed(self.conn, query, iso(self.now), str(e))
                errors.append(str(e))
            else:
                store.mark_source_ok(self.conn, query, iso(self.now))
        self.errors += errors
        return errors

    def _save_page(self, page, watermark: str | None) -> None:
        now = iso(self.now)
        fresh = now if watermark else None
        with transaction(self.conn):
            # Dibaca per halaman karena kategori bisa diubah dari web saat unduhan berjalan.
            categories = store.list_categories(self.conn, active_only=True)
            saved = [(store.upsert_paper(self.conn, paper, fresh, now), paper) for paper in page]
            if watermark:
                for (paper_id, _), _ in saved:
                    store.mark_fresh(self.conn, paper_id, now, watermark)
            new = [(paper_id, paper) for (paper_id, changed), paper in saved if changed]
            self.changed += len(new)
            self._save_matches(new, categories)


def _topic_texts(category: Category) -> list[str]:
    texts = [category.description.strip(), *(k.text for k in category.keywords)]
    return [t for t in texts if t]


def _source(category: Category) -> str:
    return json.dumps([MODEL_NAME, category.arxiv_fields, _topic_texts(category)])


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / max(float(np.linalg.norm(vector)), 1e-9)


def _fingerprint(rated) -> str:
    return hashlib.sha256(json.dumps([(id, relevant) for id, relevant, _ in rated]).encode()).hexdigest()


def _shift(topic: np.ndarray, rated) -> np.ndarray:
    """Geser topik ke paper yang relevan dan menjauhi yang tidak; makin banyak nilai, makin kuat."""
    vector = topic.copy()
    for wanted, weight in ((True, LIKED), (False, -DISLIKED)):
        blobs = [blob for _, relevant, blob in rated if relevant is wanted]
        if blobs:
            vector += weight * len(blobs) / (len(blobs) + 2) * _unpack(blobs).mean(axis=0)
    return _unit(vector)


def _pack(vector: np.ndarray) -> bytes:
    return vector.astype("<f2").tobytes()


def _unpack(blobs: list[bytes]) -> np.ndarray:
    return np.frombuffer(b"".join(blobs), "<f2").reshape(len(blobs), -1).astype(np.float32)


def _z_scores(vectors: dict[int, bytes], profile: dict | None) -> dict[int, float]:
    if not vectors or profile is None:
        return {}
    scores = _unpack(list(vectors.values())) @ _unpack([profile["vector"]])[0]
    return dict(zip(vectors, ((scores - profile["mean"]) / profile["std"]).tolist(), strict=True))
