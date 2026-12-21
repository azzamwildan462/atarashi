"""Embedding, profil kategori, dan uji filter di worker."""
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from atarashi.embedder import EmbedderUnavailable
from atarashi.models import Keyword
from atarashi.store import (
    enqueue, enqueue_preview, get_job, iso, list_papers, save_category, status, upsert_paper,
)
from atarashi.worker import run_once
from test_worker import FakeArxiv

NOW = datetime.now(UTC).replace(microsecond=0)


class FakeEmbedder:
    """Sumbu 0 = topik gerak; teks lain tersebar di sumbu lain."""

    def __init__(self, fail_after=None):
        self.seen, self.fail_after = [], fail_after

    def embed(self, texts):
        if self.fail_after is not None and len(self.seen) >= self.fail_after:
            raise EmbedderUnavailable("proses model mati")
        self.seen += texts
        out = np.zeros((len(texts), 384), np.float32)
        for row, text in zip(out, texts):
            on_topic = any(w in text.lower() for w in ("motion", "gerak"))
            if on_topic:
                row[0], row[383] = 0.9, 0.436
            else:
                row[1 + sum(map(ord, text)) % 300] = 1
        return out


@pytest.fixture
def lock(tmp_path):
    return tmp_path / "worker.lock"


@pytest.fixture
def corpus(paper):
    others = [
        replace(paper, arxiv_id=f"2612.1{i:04d}", title=f"Topik lain {i}", abstract="x",
                published=iso(NOW - timedelta(days=2)))
        for i in range(80)
    ]
    hidden = replace(paper, arxiv_id="2612.20000", title="Perencanaan gerak", abstract="lengan",
                     published=iso(NOW - timedelta(days=1)))
    return [*others, hidden]


def ids(conn, cid):
    return [p["arxiv_id"] for p in list_papers(conn, 1, cid)[0]]


def test_paper_with_other_words_is_found(conn, category, corpus, lock):
    cid = save_category(conn, category)
    assert run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW, lock, FakeEmbedder()) == 0
    assert ids(conn, cid) == ["2612.20000"]
    [match] = list_papers(conn, 1, cid)[0][0]["matches"]
    assert match["matched"] == [] and match["similarity"] >= 0.5


def test_each_paper_is_embedded_once(conn, category, corpus, lock):
    save_category(conn, category)
    embedder = FakeEmbedder()
    client = FakeArxiv({"cat:cs.RO": [corpus]})
    run_once(conn, client, NOW, lock, embedder)
    first = len(embedder.seen)
    run_once(conn, client, NOW + timedelta(hours=1), lock, embedder)
    assert first == len(corpus) + 1 and len(embedder.seen) == first  # +1 kata kunci


def test_changed_abstract_is_embedded_again(conn, category, corpus, lock):
    cid = save_category(conn, category)
    embedder = FakeEmbedder()
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW, lock, embedder)
    changed = replace(corpus[-1], title="Sudah pindah topik")
    run_once(conn, FakeArxiv({"cat:cs.RO": [[changed]]}), NOW + timedelta(hours=1), lock, embedder)
    assert ids(conn, cid) == []


def test_no_meaning_until_enough_papers_to_compare(conn, category, corpus, lock):
    cid = save_category(conn, category)
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus[-20:]]}), NOW, lock, FakeEmbedder())
    assert ids(conn, cid) == []
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW + timedelta(hours=1), lock, FakeEmbedder())
    assert ids(conn, cid) == ["2612.20000"]  # paper lama ikut dinilai begitu pembanding cukup


def test_crashing_model_falls_back_to_keywords(conn, paper, category, corpus, lock):
    cid = save_category(conn, category)
    fresh = replace(paper, published=iso(NOW - timedelta(days=1)))
    client = FakeArxiv({"cat:cs.RO": [[*corpus, fresh]]})
    assert run_once(conn, client, NOW, lock, FakeEmbedder(fail_after=0)) == 0
    assert ids(conn, cid) == [paper.arxiv_id]
    assert "mati" in status(conn, 1)["semantic_error"]
    run_once(conn, client, NOW + timedelta(hours=1), lock, FakeEmbedder())
    assert status(conn, 1)["semantic_error"] is None
    assert len(ids(conn, cid)) == 2  # disusulkan


def test_switching_meaning_off_removes_those_papers(conn, category, corpus, lock):
    cid = save_category(conn, category)
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW, lock, FakeEmbedder())
    save_category(conn, replace(category, id=cid, semantic=False))
    enqueue(conn, "refresh_category", cid)
    run_once(conn, FakeArxiv(), NOW, lock, FakeEmbedder())
    assert ids(conn, cid) == []


def test_edited_topic_uses_new_profile_at_once(conn, category, corpus, lock):
    cid = save_category(conn, replace(category, keywords=(Keyword("zebra", 3),)))
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW, lock, FakeEmbedder())
    assert "2612.20000" not in ids(conn, cid)
    save_category(conn, replace(category, id=cid))
    enqueue(conn, "refresh_category", cid)
    run_once(conn, FakeArxiv(), NOW, lock, FakeEmbedder())
    assert "2612.20000" in ids(conn, cid)


def test_embedding_continues_next_run_when_time_is_up(conn, category, corpus, lock, monkeypatch):
    monkeypatch.setattr("atarashi.worker.EMBED_BUDGET", 0)
    save_category(conn, category)
    embedder = FakeEmbedder()
    client = FakeArxiv({"cat:cs.RO": [corpus]})
    run_once(conn, client, NOW, lock, embedder)
    done = conn.execute("SELECT count(*) FROM embeddings").fetchone()[0]
    assert 0 < done < len(corpus) and status(conn, 1)["embedding_pending"] == len(corpus) - done
    run_once(conn, client, NOW + timedelta(hours=1), lock, embedder)
    assert conn.execute("SELECT count(*) FROM embeddings").fetchone()[0] > done


def test_preview_counts_without_saving(conn, category, corpus, lock):
    save_category(conn, replace(category, keywords=(Keyword("zebra", 3),)))
    run_once(conn, FakeArxiv({"cat:cs.RO": [corpus]}), NOW, lock, FakeEmbedder())
    before = conn.execute("SELECT count(*) FROM matches").fetchone()[0]
    job = enqueue_preview(conn, replace(category, name="Coba"))
    run_once(conn, FakeArxiv(), NOW, lock, FakeEmbedder())
    result = json.loads(get_job(conn, job)["result"])
    assert (result["count"], result["checked"], result["semantic"]) == (1, len(corpus), True)
    assert result["papers"][0]["title"] == "Perencanaan gerak"
    assert conn.execute("SELECT count(*) FROM matches").fetchone()[0] == before
    assert conn.execute("SELECT count(*) FROM categories").fetchone()[0] == 1


def test_preview_ignores_papers_older_than_30_days(conn, paper, category, lock):
    upsert_paper(conn, replace(paper, published=iso(NOW - timedelta(days=40))))
    job = enqueue_preview(conn, category)
    run_once(conn, FakeArxiv(), NOW, lock, None)
    result = json.loads(get_job(conn, job)["result"])
    assert (result["count"], result["checked"], result["semantic"]) == (0, 0, False)


def test_new_preview_replaces_queued_one(conn, category):
    first = enqueue_preview(conn, category)
    second = enqueue_preview(conn, category)
    assert get_job(conn, first) is None or first == second
    assert status(conn, 1)["pending_jobs"] == 0  # uji filter tidak memunculkan "Sedang memproses"
