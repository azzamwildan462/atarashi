from datetime import timedelta

import numpy as np
import pytest

from atarashi import store
from atarashi.auth import create_user
from atarashi.models import MatchResult
from atarashi.store import (
    get_paper, list_papers, purge_unmatched, save_category, set_feedback, set_match, upsert_paper,
)
from atarashi.worker import run_once
from conftest import PASSWORD, login
from test_semantic import NOW, FakeEmbedder, corpus, lock  # noqa: F401
from test_worker import FakeArxiv


@pytest.fixture
def rated(conn, paper, category):
    cid = save_category(conn, category)
    pid, _ = upsert_paper(conn, paper)
    set_match(conn, pid, cid, MatchResult(100, ("motion planning",)))
    return pid, cid


def feedback(conn, pid):
    return get_paper(conn, 1, pid)["matches"][0]["feedback"]


def test_rate_change_and_undo_from_page(client, conn, rated):
    pid, cid = rated
    url = f"/papers/{pid}/feedback"
    r = client.post(url, data={"category_id": cid, "relevant": "1"})
    assert r.status_code == 200 and "<article" in r.text and feedback(conn, pid) is True
    client.post(url, data={"category_id": cid, "relevant": "0"})
    assert feedback(conn, pid) is False and get_paper(conn, 1, pid)["read"] is True
    client.post(url, data={"category_id": cid, "relevant": ""})
    assert feedback(conn, pid) is None


def test_rate_through_api(client, conn, rated):
    pid, cid = rated
    url = f"/api/v1/categories/{cid}/papers/{pid}/feedback"
    assert client.put(url, json={"relevant": True}).json()["matches"][0]["feedback"] is True
    client.put(url, json={"relevant": None})
    assert feedback(conn, pid) is None
    assert client.put(f"/api/v1/categories/{cid}/papers/999/feedback", json={"relevant": True}).status_code == 404


def test_cannot_rate_for_others(app, conn, rated):
    pid, cid = rated
    create_user(conn, "budi", PASSWORD)
    budi = login(app, conn, "budi")
    assert budi.put(f"/api/v1/categories/{cid}/papers/{pid}/feedback", json={"relevant": True}).status_code == 404
    assert budi.post(f"/papers/{pid}/feedback", data={"category_id": cid, "relevant": "1"}).status_code == 404
    assert conn.execute("SELECT count(*) FROM feedback").fetchone()[0] == 0


def test_buttons_only_where_meaning_is_used(client, conn, rated, category):
    from dataclasses import replace
    pid, cid = rated
    assert "Tidak relevan" in client.get(f"/c/{cid}").text
    save_category(conn, replace(category, id=cid, semantic=False))
    assert "Tidak relevan" not in client.get(f"/c/{cid}").text


def test_feedback_shifts_topic_without_loading_text_again(conn, category, corpus, lock):  # noqa: F811
    cid = save_category(conn, category)
    embedder, client = FakeEmbedder(), FakeArxiv({"cat:cs.RO": [corpus]})
    run_once(conn, client, NOW, lock, embedder)
    other = conn.execute("SELECT id FROM papers WHERE title = 'Topik lain 5'").fetchone()[0]
    assert other not in [p["id"] for p in list_papers(conn, 1, cid)[0]]
    before = len(embedder.seen)
    for pid in (other,):
        set_feedback(conn, cid, pid, True)
    run_once(conn, client, NOW + timedelta(minutes=5), lock, embedder)
    assert len(embedder.seen) == before
    assert other in [p["id"] for p in list_papers(conn, 1, cid)[0]]
    set_feedback(conn, cid, other, None)
    run_once(conn, client, NOW + timedelta(minutes=10), lock, embedder)
    assert other not in [p["id"] for p in list_papers(conn, 1, cid)[0]]


def test_dislike_pushes_away(conn, category, corpus, lock):  # noqa: F811
    cid = save_category(conn, category)
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW, lock, FakeEmbedder())
    topic = np.frombuffer(store.get_profile(conn, cid)["vector"], "<f2").astype(np.float32)
    [hit] = list_papers(conn, 1, cid)[0]
    set_feedback(conn, cid, hit["id"], False)
    run_once(conn, FakeArxiv(), NOW + timedelta(minutes=5), lock, FakeEmbedder())
    after = np.frombuffer(store.get_profile(conn, cid)["vector"], "<f2").astype(np.float32)
    disliked = np.frombuffer(store.get_embeddings(conn, [hit["id"]])[hit["id"]], "<f2").astype(np.float32)
    assert abs(np.linalg.norm(after) - 1) < 0.01 and after @ disliked <= topic @ disliked + 1e-3


def test_rated_paper_is_not_purged(conn, rated):
    pid, cid = rated
    set_feedback(conn, cid, pid, False)
    conn.execute("DELETE FROM matches")
    conn.execute("UPDATE papers SET first_seen = '2020-01-01T00:00:00Z'")
    assert purge_unmatched(conn) == 0
