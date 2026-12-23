from dataclasses import replace

import pytest

from atarashi.models import Keyword, MatchResult
from atarashi.store import (
    delete_category, enqueue, finish_job, get_category, get_job, list_categories,
    list_papers, next_job, page_papers, purge_unmatched, save_category, set_match, set_notify, set_state, upsert_paper,
)


def test_upsert_same_paper_once(conn, paper):
    pid, changed = upsert_paper(conn, paper)
    assert changed
    assert upsert_paper(conn, paper) == (pid, False)
    assert upsert_paper(conn, replace(paper, title="Baru")) == (pid, True)


def test_upsert_keeps_user_state(conn, paper):
    pid, _ = upsert_paper(conn, paper)
    set_state(conn, 1, pid, saved=True)
    upsert_paper(conn, replace(paper, title="Baru"))
    assert list_papers(conn, 1, state="saved")[0][0]["id"] == pid


def test_category_roundtrip_and_update(conn, category):
    cid = save_category(conn, category)
    assert get_category(conn, cid) == replace(category, id=cid)
    changed = replace(category, id=cid, keywords=(Keyword("robot", 1),), active=False)
    assert save_category(conn, changed) == cid
    assert list_categories(conn) == [changed]
    assert list_categories(conn, active_only=True) == []


@pytest.mark.parametrize("bad,field", [
    (dict(name=" "), "name"),
    (dict(keywords=(), arxiv_fields=()), "keywords"),
    (dict(keywords=(Keyword("x", 6),)), "keywords"),
    (dict(keywords=(Keyword("--", 1),)), "keywords"),
    (dict(excluded=("!",)), "excluded"),
    (dict(arxiv_fields=("cs.RO OR all:x",)), "arxiv_fields"),
    (dict(threshold=101), "threshold"),
])
def test_invalid_category_rejected(conn, category, bad, field):
    with pytest.raises(ValueError) as e:
        save_category(conn, replace(category, **bad))
    assert e.value.field == field


def test_duplicate_category_name_rejected(conn, category):
    save_category(conn, category)
    with pytest.raises(ValueError):
        save_category(conn, replace(category, name="motion planning"))


def test_paging_has_no_gap_or_repeat(conn, make_papers):
    make_papers(65, same_published=True)
    seen, cur = [], None
    while True:
        rows, cur = list_papers(conn, 1, cursor=cur)
        seen += [r["id"] for r in rows]
        if cur is None:
            break
    assert len(seen) == len(set(seen)) == 65


def test_numbered_pages_cover_everything_once(conn, make_papers):
    make_papers(12, same_published=True)
    pages = [page_papers(conn, 1, page=n, per=5) for n in (1, 2, 3, 4)]
    assert [total for _, total in pages] == [12] * 4
    ids = [r["id"] for rows, _ in pages for r in rows]
    assert [len(rows) for rows, _ in pages] == [5, 5, 2, 0]
    assert len(set(ids)) == 12


def test_read_filter_shows_only_read(conn, make_papers):
    first, second = make_papers(2)
    set_state(conn, 1, first, read=True)
    assert [r["id"] for r in list_papers(conn, 1, state="read")[0]] == [first]
    assert page_papers(conn, 1, state="read")[1] == 1
    assert second


def test_bad_cursor_is_value_error(conn):
    with pytest.raises(ValueError):
        list_papers(conn, 1, cursor="ngawur")


def test_search_accepts_fts_syntax_as_text(conn, make_papers):
    make_papers(1)
    assert list_papers(conn, 1, q='"unclosed AND (')[0] == []
    assert len(list_papers(conn, 1, q="motion pla")[0]) == 1


def test_search_follows_title_update(conn, paper, make_papers):
    make_papers(1)
    upsert_paper(conn, replace(paper, arxiv_id="2611.00000", title="Quadruped"))
    assert len(list_papers(conn, 1, q="quadruped")[0]) == 1
    assert list_papers(conn, 1, q="arms")[0] == []


def test_list_filters_by_category_and_read_state(conn, paper, category):
    pid, _ = upsert_paper(conn, paper)
    upsert_paper(conn, replace(paper, arxiv_id="2612.00002"))
    cid = save_category(conn, category)
    set_match(conn, pid, cid, MatchResult(87, ("motion planning",)))
    rows, _ = list_papers(conn, 1, category_id=cid, state="unread")
    assert [r["id"] for r in rows] == [pid]
    assert rows[0]["matches"] == [
        {"category_id": cid, "name": "Motion Planning", "score": 87, "matched": ["motion planning"],
         "similarity": None, "feedback": None, "can_rate": True}
    ]
    assert [r["id"] for r in list_papers(conn, 1)[0]] == [pid]
    set_state(conn, 1, pid, read=True)
    assert list_papers(conn, 1, category_id=cid, state="unread")[0] == []
    set_match(conn, pid, cid, None)
    assert list_papers(conn, 1, category_id=cid)[0] == []


def test_delete_category_removes_matches(conn, paper, category):
    pid, _ = upsert_paper(conn, paper)
    cid = save_category(conn, category)
    set_match(conn, pid, cid, MatchResult(100, ()))
    delete_category(conn, cid)
    assert get_category(conn, cid) is None
    assert list_papers(conn, 1)[0] == []


def test_purge_keeps_matched_and_saved(conn, old_papers):
    assert purge_unmatched(conn) == 1


def test_queued_job_not_duplicated(conn):
    a = enqueue(conn, "run_now")
    assert enqueue(conn, "run_now") == a
    assert next_job(conn)["id"] == a
    assert enqueue(conn, "run_now") != a  # yang pertama sudah berjalan


def test_job_lifecycle(conn):
    a = enqueue(conn, "run_now")
    next_job(conn)
    assert next_job(conn) is None
    finish_job(conn, a, error="gagal")
    assert (get_job(conn, a)["status"], get_job(conn, a)["error"]) == ("failed", "gagal")


def test_stale_running_job_is_requeued(conn):
    a = enqueue(conn, "run_now")
    next_job(conn)
    conn.execute("UPDATE jobs SET started_at = strftime('%Y-%m-%dT%H:%M:%SZ','now','-31 minutes')")
    assert next_job(conn)["id"] == a


def test_arxiv_field_case_is_corrected(conn, category):
    cid = save_category(conn, replace(category, arxiv_fields=("cs.ro", "MATH.oc", "quant-ph")))
    assert get_category(conn, cid).arxiv_fields == ("cs.RO", "math.OC", "quant-ph")


@pytest.mark.parametrize("field,hint", [("cs", "cs.RO"), ("robotics", ""), ("cs.ZZ", "")])
def test_unknown_arxiv_field_rejected(conn, category, field, hint):
    with pytest.raises(ValueError, match=field) as e:
        save_category(conn, replace(category, arxiv_fields=(field,)))
    assert e.value.field == "arxiv_fields" and hint in str(e.value)


def notify_since(conn, cid):
    return conn.execute("SELECT notify_since FROM categories WHERE id = ?", (cid,)).fetchone()[0]


def test_notifications_start_when_switched_on(conn, category):
    """Waktu mulai dicatat supaya paper selama senyap tidak terkirim sekaligus nanti."""
    cid = save_category(conn, replace(category, notify=False))
    assert get_category(conn, cid).notify is False and notify_since(conn, cid) is None
    set_notify(conn, 1, cid, True)
    assert get_category(conn, cid).notify is True and notify_since(conn, cid) >= "2026"


def test_editing_keeps_original_notification_start(conn, category):
    cid = save_category(conn, category)
    conn.execute("UPDATE categories SET notify_since = '2020-01-01T00:00:00Z'")
    save_category(conn, replace(category, id=cid, name="Ganti"))
    set_notify(conn, 1, cid, True)
    assert notify_since(conn, cid) == "2020-01-01T00:00:00Z"
