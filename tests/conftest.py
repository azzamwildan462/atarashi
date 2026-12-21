from dataclasses import replace

import pytest

from atarashi.db import connect
from atarashi.models import Category, Keyword, Paper
from atarashi.store import save_category, set_match, set_state, upsert_paper
from atarashi.models import MatchResult


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "atarashi.db")
    yield c
    c.close()


@pytest.fixture
def paper():
    return Paper(
        arxiv_id="2612.00001",
        title="Motion Planning for Arms",
        abstract="We study planning.",
        authors=("Ada Lovelace", "Alan Turing"),
        published="2026-12-18T10:00:00Z",
        updated="2026-12-18T10:00:00Z",
        categories=("cs.RO",),
        url="https://arxiv.org/abs/2612.00001",
        doi=None,
    )


@pytest.fixture
def category():
    return Category(
        id=None,
        name="Motion Planning",
        description="",
        keywords=(Keyword("motion planning", 3),),
        excluded=(),
        arxiv_fields=("cs.RO",),
    )


@pytest.fixture
def make_papers(conn, paper):
    def make(n, same_published=False):
        ids = []
        for i in range(n):
            published = paper.published if same_published else f"2026-11-{i % 28 + 1:02d}T00:00:00Z"
            p = replace(paper, arxiv_id=f"2611.{i:05d}", published=published)
            ids.append(upsert_paper(conn, p)[0])
        return ids

    return make


@pytest.fixture
def old_papers(conn, make_papers, category):
    matched, saved, plain = make_papers(3)
    set_match(conn, matched, save_category(conn, category), MatchResult(100, ("x",)))
    set_state(conn, saved, saved=True)
    conn.execute("UPDATE papers SET first_seen = strftime('%Y-%m-%dT%H:%M:%SZ','now','-91 days')")
    return matched, saved, plain
