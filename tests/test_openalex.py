import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from atarashi.arxiv import SourceError
from atarashi.auth import create_user
from atarashi.matching import match
from atarashi.models import Entity, Keyword, MatchResult, Paper
from atarashi.openalex import OpenAlex, parse_work
from atarashi.queries import build_queries
from atarashi.store import (
    InvalidCategory, get_category, get_paper, list_papers, save_category, set_match, set_state, upsert_paper,
)
from atarashi.worker import run_once
from conftest import PASSWORD, login
from test_worker import FakeArxiv

SAMPLE = json.loads((Path(__file__).parent / "fixtures/openalex.json").read_text())
ETH, SIEGWART = Entity("I35440088", "ETH Zurich"), Entity("A5083003222", "Roland Siegwart")
NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)


@pytest.fixture
def eth(category):
    return replace(category, name="ETH", keywords=(), arxiv_fields=(), institutions=(ETH,))


@pytest.fixture
def journal(paper):
    """Paper yang sama dari OpenAlex, versi jurnal tanpa tautan arXiv."""
    return replace(paper, arxiv_id=None, openalex_id="W9", doi="10.1/x", categories=(),
                   url="https://doi.org/10.1/x", origins=("A1", "I35440088"))


# --- membaca respons -------------------------------------------------------

def test_real_works_are_parsed():
    a, b, c = map(parse_work, SAMPLE["results"])
    assert a.arxiv_id and a.doi is None and a.url == f"https://arxiv.org/abs/{a.arxiv_id}"
    assert b.arxiv_id and b.doi.startswith("10.") and "10.48550" not in b.doi
    assert c.arxiv_id is None and c.url.startswith("https://") and len(c.abstract.split()) > 10
    assert "I35440088" in a.origins and "I35440088" in c.origins
    for p in (a, b, c):
        assert p.openalex_id.startswith("W") and p.origins and p.authors
        assert p.categories == () and p.published.endswith("T00:00:00Z")


def test_parse_handles_missing_and_hostile_values():
    work = {"id": "https://openalex.org/W1", "display_name": "A <i>very</i> &amp; odd title, a < b",
            "publication_date": "2026-12-01", "doi": None, "abstract_inverted_index": None,
            "authorships": [{"author": {"id": None, "display_name": None}, "institutions": []}],
            "locations": None, "primary_location": {"landing_page_url": "javascript:alert(1)"}}
    p = parse_work(work)
    assert p.title == "A very & odd title, a < b" and p.url == "https://openalex.org/W1"
    assert parse_work(work | {"display_name": None}) is None
    assert parse_work(work | {"publication_date": None}) is None


# --- klien -----------------------------------------------------------------

def client(handler, key=None):
    return OpenAlex(httpx.Client(transport=httpx.MockTransport(handler)), key, sleep=lambda s: None)


def test_fetch_pages_and_filters():
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json=SAMPLE | {"meta": {"count": 6}})

    pages = list(client(handler, "kunci").fetch("openalex:I35440088", NOW - timedelta(days=14), NOW))
    assert [len(p) for p in pages] == [3, 3] and [s["page"] for s in seen] == ["1", "2"]
    assert "cursor" not in seen[0]  # kursor butuh key, nomor halaman tidak
    # OpenAlex memotong daftar di 100 penulis, jadi kampus yang dicari bisa tidak ikut di datanya
    assert all("I35440088" in p.origins for page in pages for p in page)
    f = seen[0]["filter"]
    assert "authorships.institutions.lineage:I35440088" in f and seen[0]["api_key"] == "kunci"
    assert "from_publication_date:2026-12-07" in f and "to_publication_date:2026-12-21" in f


def test_author_and_keyword_filters():
    seen = []

    def handler(request):
        seen.append(request.url.params["filter"])
        return httpx.Response(200, json={"meta": {"count": 0, "next_cursor": None}, "results": []})

    c = client(handler)
    list(c.fetch("openalex:A5", NOW, NOW))
    list(c.fetch("openalex:search:motion planning|path planning", NOW, NOW))
    assert "authorships.author.id:A5" in seen[0]
    assert 'title_and_abstract.search:"motion planning"|"path planning"' in seen[1]


@pytest.mark.parametrize("status,tries", [(500, 3), (401, 1), (429, 1)])
def test_failures_become_source_errors_without_key(status, tries, caplog):
    calls = []
    caplog.set_level(logging.DEBUG)

    def handler(request):
        calls.append(1)
        return httpx.Response(status, headers={"Retry-After": "20000"}, json={})

    with pytest.raises(SourceError) as e:
        list(client(handler, "RAHASIA").fetch("openalex:I1", NOW, NOW))
    assert len(calls) == tries and "RAHASIA" not in str(e.value) + caplog.text


def test_too_many_results_is_an_error_not_silent_truncation():
    handler = lambda r: httpx.Response(200, json=SAMPLE | {"meta": {"count": 10_001}})
    with pytest.raises(SourceError, match="terlalu banyak"):
        list(client(handler).fetch("openalex:I1", NOW, NOW))


def test_network_error_hides_key():
    def boom(request):
        raise httpx.ConnectError(f"gagal {request.url}")

    with pytest.raises(SourceError) as e:
        list(client(boom, "RAHASIA").fetch("openalex:I1", NOW, NOW))
    assert "RAHASIA" not in str(e.value) and e.value.__cause__ is None


def test_unreadable_answer_is_an_error():
    for body in ({"meta": {}}, {"meta": {"count": 5, "next_cursor": None}, "results": []}, []):
        with pytest.raises(SourceError):
            list(client(lambda r: httpx.Response(200, json=body)).fetch("openalex:I1", NOW, NOW))


# --- kueri dan pencocokan --------------------------------------------------

def test_queries(category, eth):
    assert build_queries([eth]) == ["openalex:I35440088"]
    topic = replace(eth, keywords=(Keyword("robot", 3),))
    assert build_queries([topic]) == ["openalex:I35440088"]
    assert build_queries([replace(category, authors=(SIEGWART,))]) == ["cat:cs.RO", "openalex:A5083003222"]
    assert build_queries([replace(category, journals=True)]) == ["cat:cs.RO", "openalex:search:motion planning"]


def test_origin_rules(paper, eth, category):
    mine = replace(paper, origins=("A1", "I35440088"))
    assert match(mine, eth) == MatchResult(100, ("ETH Zurich",))
    assert match(replace(paper, origins=("I2",)), eth) is None and match(paper, eth) is None
    # antarjenis DAN: asal cocok tetapi topik tidak
    assert match(mine, replace(eth, keywords=(Keyword("protein", 5),))) is None
    both = match(mine, replace(eth, keywords=(Keyword("motion planning", 3),)))
    assert both.matched == ("ETH Zurich", "motion planning")
    # kampus ATAU penulis
    follow = replace(eth, authors=(SIEGWART,))
    assert match(replace(paper, origins=("A5083003222",)), follow).matched == ("Roland Siegwart",)


def test_author_name_is_fallback_only_without_data(paper, eth):
    c = replace(eth, institutions=(), authors=(SIEGWART,))
    named = replace(paper, authors=("X", "Roland  SIEGWART"))
    assert match(named, c).matched == ("Roland Siegwart (nama sama)",)
    assert match(replace(named, origins=("A777",)), c) is None


def test_field_filter_for_papers_outside_arxiv(journal, category):
    assert match(journal, category) is None
    assert match(journal, replace(category, journals=True)).score == 100


def test_save_and_validate(conn, eth):
    c = replace(eth, authors=(SIEGWART,), journals=True)
    assert get_category(conn, save_category(conn, c)) == replace(c, id=1)
    for bad in (dict(institutions=(Entity("X1", "a"),)), dict(authors=(Entity("I5", "a"),)),
                dict(institutions=(Entity("I1", ""),)), dict(institutions=())):
        with pytest.raises(InvalidCategory):
            save_category(conn, replace(eth, name="B", **bad))


# --- gabung dobel ----------------------------------------------------------

@pytest.mark.parametrize("first,second", [("arxiv", "journal"), ("journal", "arxiv")])
def test_same_paper_from_two_sources_is_one(conn, paper, journal, first, second):
    kinds = {"arxiv": paper, "journal": journal}
    a, _ = upsert_paper(conn, kinds[first])
    b, changed = upsert_paper(conn, kinds[second])
    assert a == b and changed
    row = conn.execute("SELECT * FROM papers").fetchall()
    assert len(row) == 1 and row[0]["arxiv_id"] == "2612.00001" and row[0]["doi"] == "10.1/x"
    assert row[0]["url"] == paper.url and json.loads(row[0]["origins"]) == ["A1", "I35440088"]
    for again in (paper, journal):
        assert upsert_paper(conn, again) == (a, False)  # tidak bolak-balik berubah


def test_different_papers_stay_apart(conn, paper, journal):
    upsert_paper(conn, paper)
    for other in (replace(journal, title="Motion Planning for Legs"), replace(journal, authors=("Bob Lain",)),
                  replace(journal, published="2023-01-01T00:00:00Z")):
        upsert_paper(conn, replace(other, openalex_id=f"W{hash(other)}", doi=None))
    assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 4
    # dua ID arXiv berbeda tidak pernah digabung walaupun DOI-nya sama
    upsert_paper(conn, replace(paper, arxiv_id="2612.1", title="Bagian satu saja", doi="10.9/z"))
    upsert_paper(conn, replace(paper, arxiv_id="2612.2", title="Bagian dua saja", doi="10.9/Z"))
    assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 6


def test_late_link_merges_rows_and_keeps_user_state(conn, paper, journal, category):
    cid = save_category(conn, category)
    old, _ = upsert_paper(conn, replace(journal, title="Judul lama yang berbeda"))
    set_state(conn, 1, old, saved=True)
    set_match(conn, old, cid, MatchResult(70, ()))
    new, _ = upsert_paper(conn, paper)
    assert old != new
    kept, _ = upsert_paper(conn, replace(journal, arxiv_id=paper.arxiv_id))
    assert kept == new and get_paper(conn, 1, new)["saved"] is True
    assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


# --- worker ----------------------------------------------------------------

def test_affiliation_arriving_late_adds_paper(conn, paper, category, eth, tmp_path):
    save_category(conn, category)
    cid = save_category(conn, eth)
    known = replace(paper, openalex_id="W9", categories=(), origins=("I35440088",))
    run_once(conn, FakeArxiv({"cat:cs.RO": [[paper]]}), NOW, tmp_path / "l")
    assert list_papers(conn, 1, cid)[0] == []
    source = FakeArxiv({"openalex:I35440088": [[known]]})
    run_once(conn, source, NOW + timedelta(hours=7), tmp_path / "l")
    [p] = list_papers(conn, 1, cid)[0]
    assert p["matches"][0]["matched"] and "origins" not in p


def test_openalex_runs_every_six_hours_with_two_week_overlap(conn, eth, tmp_path):
    save_category(conn, eth)
    source = FakeArxiv()
    for hours in (0, 1, 5, 6):
        run_once(conn, source, NOW + timedelta(hours=hours), tmp_path / "l")
    assert len(source.calls) == 2
    assert source.calls[1][1] == NOW - timedelta(days=14)


# --- web -------------------------------------------------------------------

@pytest.fixture
def web(app, client):
    def handler(request):
        q, key = request.url.params["q"], request.url.params.get("api_key")
        if key and key != "benar":
            return httpx.Response(401, json={})
        if q == "mati":
            return httpx.Response(500)
        kind = "I" if "institutions" in request.url.path else "A"
        return httpx.Response(200, json={"results": [
            {"id": f"https://openalex.org/{kind}35440088", "display_name": f"{q} & Co", "hint": "Zurich", "works_count": 5}]})

    app.state.openalex_transport = httpx.MockTransport(handler)
    return client


def test_lookup(web):
    r = web.get("/lookup/institutions?q=eth")
    assert "I35440088|eth &amp; Co" in r.text
    api = web.get("/api/v1/lookup/authors?q=eth").json()
    assert api == [{"id": "A35440088", "name": "eth & Co", "hint": "Zurich", "works": 5}]
    assert web.get("/lookup/institutions?q=e").text.strip() == ""
    assert "role=\"alert\"" in web.get("/lookup/institutions?q=mati").text
    assert web.get("/api/v1/lookup/institutions?q=mati").status_code == 502
    assert web.get("/lookup/lain?q=eth").status_code == 422


def test_category_form_with_origin(web, conn):
    data = {"name": "ETH", "threshold": "50", "active": "1", "journals": "1", "kw_text": "", "kw_weight": "3",
            "institution": ["I35440088|ETH Zurich"], "author": ["A5|Ada | Co"]}
    r = web.post("/categories/new", data=data)
    assert r.status_code == 303
    c = get_category(conn, 1)
    assert c.institutions == (ETH,) and c.authors == (Entity("A5", "Ada | Co"),) and c.journals
    html = web.get("/categories/1/edit").text
    assert 'value="I35440088|ETH Zurich"' in html and re_checked(html, "journals")
    bad = web.post("/categories/new", data=data | {"name": "", "institution": ["I35440088|ETH Zurich"]})
    assert bad.status_code == 422 and 'value="I35440088|ETH Zurich"' in bad.text
    assert web.post("/categories/new", data=data | {"name": "Z", "institution": ["ngawur"]}).status_code == 422


def re_checked(html, name):
    import re
    return re.search(rf'name="{name}"[^>]*checked', html)


def test_settings_show_names_not_ids(web, conn, eth, tmp_path):
    save_category(conn, eth)
    run_once(conn, FakeArxiv(), NOW, tmp_path / "l")
    html = web.get("/settings").text
    assert "ETH Zurich" in html and "openalex:I35440088" not in html


def test_key_managed_by_superadmin(app, web, conn, data_dir):
    file = data_dir / "openalex-key"
    assert web.post("/accounts/openalex", data={"key": "salah"}).status_code == 422 and not file.exists()
    assert web.post("/accounts/openalex", data={"key": " benar "}).status_code == 303
    assert file.read_text() == "benar" and file.stat().st_mode & 0o777 == 0o600
    assert "benar<" not in web.get("/accounts").text
    create_user(conn, "budi", PASSWORD)
    assert login(app, conn, "budi").post("/accounts/openalex/remove").status_code == 403
    web.post("/accounts/openalex/remove")
    assert not file.exists()


def test_preview_says_when_source_never_fetched(conn, eth, tmp_path):
    from atarashi.store import enqueue_preview, get_job
    job = enqueue_preview(conn, eth)
    run_once(conn, FakeArxiv(), NOW, tmp_path / "l")
    assert json.loads(get_job(conn, job)["result"])["unfetched"] is True
