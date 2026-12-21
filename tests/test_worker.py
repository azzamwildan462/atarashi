import fcntl
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from atarashi.arxiv import SourceError
from atarashi.models import Keyword
from atarashi.store import (
    delete_category, enqueue, get_job, iso, list_papers, next_job, save_category, source_states, list_runs,
)
from atarashi.worker import run_once

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class FakeArxiv:
    """Mengembalikan paper dalam jendela waktu; Exception di daftar halaman akan dilempar."""

    def __init__(self, pages=None, hook=None):
        self.pages, self.hook, self.calls = pages or {}, hook, []

    def fetch(self, query, since, until):
        self.calls.append((query, since, until))
        if self.hook:
            self.hook()
        for page in self.pages.get(query, []):
            if isinstance(page, Exception):
                raise page
            yield [p for p in page if iso(since) <= p.published <= iso(until)]


@pytest.fixture
def lock(tmp_path):
    return tmp_path / "worker.lock"


def state(conn, query="cat:cs.RO"):
    return next(s for s in source_states(conn) if s["query"] == query)


def test_new_paper_lands_in_category(conn, paper, category, lock):
    cid = save_category(conn, category)
    unrelated = replace(paper, arxiv_id="2612.00002", title="Lain")
    assert run_once(conn, FakeArxiv({"cat:cs.RO": [[paper, unrelated]]}), NOW, lock) == 0
    assert [p["arxiv_id"] for p in list_papers(conn, category_id=cid)[0]] == ["2612.00001"]
    assert list_runs(conn)[0]["ok"] == 1


def test_watermark_unchanged_when_page_two_fails(conn, paper, category, lock):
    save_category(conn, category)
    run_once(conn, FakeArxiv(), NOW, lock)
    later = NOW + timedelta(hours=1)
    client = FakeArxiv({"cat:cs.RO": [[paper], SourceError("putus")]})
    assert run_once(conn, client, later, lock) == 1
    assert len(list_papers(conn)[0]) == 1
    s = state(conn)
    assert (s["watermark"], s["error"], s["failing_since"]) == (iso(NOW), "putus", iso(later))


def test_failing_since_kept_then_cleared(conn, category, lock):
    save_category(conn, category)
    broken = FakeArxiv({"cat:cs.RO": [SourceError("putus")]})
    run_once(conn, broken, NOW, lock)
    run_once(conn, broken, NOW + timedelta(hours=1), lock)
    assert state(conn)["failing_since"] == iso(NOW)
    run_once(conn, FakeArxiv(), NOW + timedelta(hours=2), lock)
    assert (state(conn)["failing_since"], state(conn)["error"]) == (None, None)


def test_other_query_continues_after_failure(conn, paper, category, lock):
    save_category(conn, replace(category, arxiv_fields=("cs.AI", "cs.RO")))
    client = FakeArxiv({"cat:cs.AI": [SourceError("putus")], "cat:cs.RO": [[paper]]})
    assert run_once(conn, client, NOW, lock) == 1
    assert len(list_papers(conn, matched_only=True)[0]) == 1


def test_late_announced_paper_found(conn, paper, category, lock):
    save_category(conn, category)
    run_once(conn, FakeArxiv(), NOW, lock)
    late = replace(paper, published=iso(NOW - timedelta(days=4)))
    run_once(conn, FakeArxiv({"cat:cs.RO": [[late]]}), NOW + timedelta(hours=1), lock)
    assert len(list_papers(conn, matched_only=True)[0]) == 1


def test_long_downtime_capped_at_30_days(conn, category, lock):
    save_category(conn, category)
    run_once(conn, FakeArxiv(), NOW - timedelta(days=60), lock)
    client = FakeArxiv()
    run_once(conn, client, NOW, lock)
    assert client.calls[0][1] == NOW - timedelta(days=30)


def test_not_due_is_skipped_but_run_now_forces(conn, category, lock):
    save_category(conn, category)
    run_once(conn, FakeArxiv(), NOW, lock)
    soon, client = NOW + timedelta(minutes=30), FakeArxiv()
    run_once(conn, client, soon, lock)
    assert client.calls == []
    enqueue(conn, "run_now")
    run_once(conn, client, soon, lock)
    assert len(client.calls) == 1


def test_job_added_during_run_is_processed(conn, category, lock):
    save_category(conn, category)
    jobs = []
    client = FakeArxiv(hook=lambda: jobs or jobs.append(enqueue(conn, "run_now")))
    run_once(conn, client, NOW, lock)
    assert get_job(conn, jobs[0])["status"] == "done"
    assert len(client.calls) == 2


def test_failed_fetch_marks_job_failed(conn, category, lock):
    save_category(conn, category)
    job = enqueue(conn, "run_now")
    client = FakeArxiv({"cat:cs.RO": [SourceError("putus")]})
    assert run_once(conn, client, NOW, lock) == 1
    assert (get_job(conn, job)["status"], get_job(conn, job)["error"]) == ("failed", "putus")
    assert len(client.calls) == 1  # tidak diulang lagi pada proses yang sama


def test_second_worker_exits_zero(conn, category, lock):
    save_category(conn, category)
    client = FakeArxiv()
    with lock.open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert run_once(conn, client, NOW, lock) == 0
    assert client.calls == []


def test_edited_keywords_drop_old_match(conn, paper, category, lock):
    cid = save_category(conn, category)
    run_once(conn, FakeArxiv({"cat:cs.RO": [[paper]]}), NOW, lock)
    save_category(conn, replace(category, id=cid, keywords=(Keyword("drone", 3),)))
    enqueue(conn, "refresh_category", cid)
    client = FakeArxiv()
    run_once(conn, client, NOW, lock)
    assert list_papers(conn, category_id=cid)[0] == []
    assert client.calls == []  # paper lokal sudah lengkap, tidak perlu mengunduh ulang


def test_second_category_filled_from_local_papers(conn, paper, category, lock):
    save_category(conn, category)
    run_once(conn, FakeArxiv({"cat:cs.RO": [[paper]]}), NOW, lock)
    cid = save_category(conn, replace(category, name="Lengan", keywords=(Keyword("arm", 3),)))
    enqueue(conn, "refresh_category", cid)
    run_once(conn, FakeArxiv(), NOW, lock)
    assert len(list_papers(conn, category_id=cid)[0]) == 1


def test_category_deleted_during_fetch(conn, paper, category, lock):
    cid = save_category(conn, category)
    client = FakeArxiv({"cat:cs.RO": [[paper]]}, hook=lambda: delete_category(conn, cid))
    assert run_once(conn, client, NOW, lock) == 0


def test_state_of_removed_query_is_dropped(conn, category, lock):
    cid = save_category(conn, category)
    run_once(conn, FakeArxiv({"cat:cs.RO": [SourceError("putus")]}), NOW, lock)
    delete_category(conn, cid)
    assert run_once(conn, FakeArxiv(), NOW, lock) == 0
    assert source_states(conn) == []


def test_unexpected_error_is_recorded(conn, category, lock):
    save_category(conn, category)
    client = FakeArxiv({"cat:cs.RO": [RuntimeError("kejutan")]})
    with pytest.raises(RuntimeError):
        run_once(conn, client, NOW, lock)
    assert "kejutan" in list_runs(conn)[0]["error"]


def test_job_of_killed_worker_is_resumed_at_once(conn, category, lock):
    save_category(conn, category)
    job = enqueue(conn, "run_now")
    next_job(conn)  # worker mati di sini
    run_once(conn, FakeArxiv(), NOW, lock)
    assert get_job(conn, job)["status"] == "done"
