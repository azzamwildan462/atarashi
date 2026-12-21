import fcntl
import itertools
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import store
from .arxiv import SourceError
from .db import transaction
from .matching import match
from .queries import build_queries
from .store import iso

INTERVAL = timedelta(minutes=55)
OVERLAP = timedelta(days=5)   # arXiv mengumumkan paper beberapa hari setelah tanggal submit
MAX_WINDOW = timedelta(days=30)

log = logging.getLogger("atarashi.worker")


def run_once(conn: sqlite3.Connection, client, now: datetime, lock_path: Path) -> int:
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("worker lain sedang berjalan")
            return 0
        # Lock sudah didapat, jadi job "running" pasti milik worker yang mati.
        store.requeue_running(conn)
        return _Run(conn, client, now).execute()


class _Run:
    def __init__(self, conn, client, now: datetime):
        self.conn, self.client, self.now = conn, client, now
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
            store.purge_unmatched(self.conn)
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
        return last is None or last <= iso(self.now - INTERVAL)

    def _drain_jobs(self) -> None:
        while job := store.next_job(self.conn):
            try:
                if job["kind"] == "run_now":
                    errors = self._fetch(self._active_queries())
                else:
                    errors = self._refresh_category(job["category_id"])
            except Exception as e:
                store.finish_job(self.conn, job["id"], error=f"{type(e).__name__}: {e}")
                raise
            store.finish_job(self.conn, job["id"], error="; ".join(errors) or None)

    def _refresh_category(self, category_id: int) -> list[str]:
        category = store.get_category(self.conn, category_id)
        if category is None:
            return []
        errors = []
        if category in store.list_categories(self.conn, active_only=True):
            # Kueri yang sudah pernah sukses punya paper 30 hari terakhir di database lokal.
            unseen = [q for q in build_queries([category]) if not self._state(q).get("watermark")]
            errors = self._fetch(unseen)
        self._rematch(category_id)
        return errors

    def _rematch(self, category_id: int) -> None:
        papers = store.iter_papers(self.conn)
        while batch := list(itertools.islice(papers, 200)):
            with transaction(self.conn):
                category = store.get_category(self.conn, category_id)
                if category is None:
                    return
                for paper_id, paper in batch:
                    store.set_match(self.conn, paper_id, category_id, match(paper, category))

    def _fetch(self, queries: list[str]) -> list[str]:
        errors = []
        for query in queries:
            self.attempted.add(query)
            since = self.now - MAX_WINDOW
            if watermark := self._state(query).get("watermark"):
                seen = datetime.strptime(watermark, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                since = max(since, seen - OVERLAP)
            try:
                for page in self.client.fetch(query, since, self.now):
                    self._save_page(page)
            except SourceError as e:
                log.warning("%s gagal: %s", query, e)
                store.mark_source_failed(self.conn, query, iso(self.now), str(e))
                errors.append(str(e))
            else:
                store.mark_source_ok(self.conn, query, iso(self.now))
        self.errors += errors
        return errors

    def _save_page(self, page) -> None:
        with transaction(self.conn):
            # Dibaca per halaman karena kategori bisa diubah dari web saat unduhan berjalan.
            categories = store.list_categories(self.conn, active_only=True)
            for paper in page:
                paper_id, changed = store.upsert_paper(self.conn, paper)
                if changed:
                    self.changed += 1
                    for c in categories:
                        store.set_match(self.conn, paper_id, c.id, match(paper, c))
