import json
import re
from dataclasses import replace

import pytest

from atarashi.models import MatchResult
from atarashi.store import (
    enqueue, finish_run, get_category, list_categories, list_papers, mark_source_ok, save_category,
    set_match, set_state, start_run, upsert_paper,
)
from conftest import PASSWORD


@pytest.fixture
def add_paper(conn, paper, category):
    cid = save_category(conn, category)

    def add(**changes):
        pid, _ = upsert_paper(conn, replace(paper, **changes))
        set_match(conn, pid, cid, MatchResult(87, ("motion planning",)))
        return pid

    add.category_id = cid
    return add


def form(client, **values):
    return {"csrf": client.headers["X-CSRF-Token"], "name": "Baru", "kw_text": ["drone", ""],
            "kw_weight": ["3", "1"], "arxiv_fields": "cs.RO, cs.AI", "excluded": "",
            "threshold": "50", "active": "1", **values}


@pytest.mark.parametrize("path", ["/", "/c/1", "/categories/new", "/settings"])
def test_pages_redirect_to_login(anon, path):
    r = anon.get(path)
    assert (r.status_code, r.headers["location"]) == (303, "/login")


def test_wrong_password_shows_message_on_page(anon):
    r = anon.post("/login", data={"username": "admin", "password": "salah-sekali"})
    assert r.status_code == 401 and "Username atau password salah" in r.text and "<form" in r.text


def test_empty_home_invites_first_category(client):
    html = client.get("/").text
    assert "Belum ada kategori" in html and "/categories/new" in html


def test_title_is_escaped(client, add_paper):
    add_paper(title="<script>alert(1)</script> $x<y$")
    html = client.get("/").text
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html


def test_only_http_links_rendered(client, add_paper):
    add_paper(url="javascript:alert(1)")
    assert "javascript:alert" not in client.get("/").text


def test_card_shows_reason_and_short_author_list(client, add_paper):
    add_paper(authors=("A Satu", "B Dua", "C Tiga", "D Empat"))
    html = client.get("/").text
    assert "87" in html and "motion planning" in html
    assert "A Satu, B Dua, C Tiga dkk." in html and "D Empat" not in html


def test_dates_use_local_timezone(client, add_paper):
    add_paper(published="2026-12-17T20:00:00Z")  # sudah 18 Desember di Jakarta
    assert "18 Des 2026" in client.get("/").text


def test_form_keeps_input_on_error(client):
    r = client.post("/categories/new", data=form(client, name="", excluded="protein"))
    assert r.status_code == 422
    assert "Nama wajib diisi" in r.text and 'value="drone"' in r.text and "protein" in r.text


def test_non_numeric_weight_is_form_error(client):
    r = client.post("/categories/new", data=form(client, kw_weight=["abc", "1"]))
    assert r.status_code == 422 and "Bobot" in r.text


def test_create_and_edit_category(client, conn, data_dir):
    r = client.post("/categories/new", data=form(client))
    c = list_categories(conn)[0]
    assert (r.status_code, r.headers["location"]) == (303, f"/c/{c.id}")
    assert (data_dir / "trigger").exists()
    assert [k.text for k in c.keywords] == ["drone"] and c.arxiv_fields == ("cs.RO", "cs.AI")
    assert 'value="drone"' in client.get(f"/categories/{c.id}/edit").text
    values = form(client, name="Ganti")
    del values["active"]
    client.post(f"/categories/{c.id}/edit", data=values)
    assert (get_category(conn, c.id).name, get_category(conn, c.id).active) == ("Ganti", False)


def test_delete_category(client, conn, add_paper):
    assert client.post(f"/categories/{add_paper.category_id}/delete").status_code == 303
    assert list_categories(conn) == []


def test_missing_category_is_404(client):
    assert client.get("/c/99").status_code == 404
    assert client.get("/categories/99/edit").status_code == 404


def test_unread_counts_per_category(client, conn, add_paper):
    first = add_paper()
    add_paper(arxiv_id="2612.00002")
    set_state(conn, 1, first, read=True)
    html = client.get("/").text
    link = re.search(rf'<a[^>]*href="/c/{add_paper.category_id}".*?</a>', html, re.S).group(0)
    assert ">1<" in link


def test_buttons_change_state(client, conn, add_paper):
    pid = add_paper()
    r = client.post(f"/papers/{pid}/state", data={"saved": "1"})
    assert r.status_code == 200 and "Tersimpan" in r.text
    assert list_papers(conn, 1, state="saved")[0][0]["id"] == pid


def test_mark_all_read(client, conn, add_paper):
    add_paper()
    client.post("/read-all", data={"category_id": str(add_paper.category_id), "up_to": "999"})
    assert list_papers(conn, 1, state="unread")[0] == []


def test_home_shows_ten_per_page_with_page_links(client, add_paper):
    for i in range(12):
        add_paper(arxiv_id=f"2612.1{i:04d}")
    first = client.get("/").text
    assert first.count("<article") == 10 and "Halaman 1 dari 2" in first
    assert 'href="/?state=unread&amp;q=&amp;per=10&amp;page=2"' in first
    assert client.get("/?page=2").text.count("<article") == 2
    assert client.get("/?per=5&page=3").text.count("<article") == 2


@pytest.mark.parametrize("query", ["per=7", "per=0", "page=0"])
def test_bad_page_size_rejected(client, query):
    assert client.get(f"/?{query}").status_code == 422


def test_read_tab_lists_read_papers(client, conn, add_paper):
    read = add_paper(title="Sudah kubaca")
    add_paper(arxiv_id="2612.00002", title="Belum kubaca")
    set_state(conn, 1, read, read=True)
    html = client.get("/?state=read").text
    assert "Sudah kubaca" in html and "Belum kubaca" not in html
    assert 'aria-current="true">Sudah dibaca' in html


def test_keyword_rows_can_be_removed(client, conn, category):
    cid = save_category(conn, category)
    html = client.get(f"/categories/{cid}/edit").text
    rows = re.findall(r'<div class="kw">.*?</div>', html, re.S)
    assert rows and all("data-remove-keyword" in row for row in rows)


def test_stale_source_warning(client, conn, add_paper):
    assert "Sumber bermasalah" not in client.get("/").text
    mark_source_ok(conn, "cat:cs.RO", "2020-01-01T00:00:00Z")
    assert "Sumber bermasalah" in client.get("/").text


def test_progress_polls_then_refreshes(client, conn, add_paper):
    enqueue(conn, "run_now")
    assert "Sedang memproses" in client.get("/").text
    assert "HX-Refresh" not in client.get("/progress").headers
    conn.execute("UPDATE jobs SET status = 'done'")
    assert client.get("/progress").headers["HX-Refresh"] == "true"


def test_change_password(client):
    csrf = client.headers["X-CSRF-Token"]
    new = "rahasia-yang-baru"
    bad = client.post("/settings/password", data={"csrf": csrf, "old": "keliru", "new": new})
    assert bad.status_code == 422 and "Password lama salah" in bad.text
    r = client.post("/settings/password", data={"csrf": csrf, "old": PASSWORD, "new": new})
    assert (r.status_code, r.headers["location"]) == (303, "/login")
    assert client.post("/login", data={"username": "admin", "password": new}).status_code == 303


def test_run_now_button(client, data_dir):
    assert client.post("/settings/run").status_code == 303
    assert (data_dir / "trigger").exists()


def test_no_external_assets(client, add_paper):
    add_paper()
    for path in ("/login", "/", "/categories/new", "/settings"):
        r = client.get(path)
        assert not re.search(r'<(script|link|img)[^>]*(src|href)="(https?:)?//', r.text)
        assert "default-src 'self'" in r.headers["content-security-policy"]
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/htmx.min.js").status_code == 200


def hidden(html, action):
    block = re.search(rf'<form[^>]*action="{action}".*?</form>', html, re.S).group(0)
    return dict(re.findall(r'name="(\w+)" value="([^"]*)"', block))


def test_mark_all_read_respects_search(client, conn, add_paper):
    drone = add_paper(title="Drone racing")
    other = add_paper(arxiv_id="2612.00002")
    url = f"/c/{add_paper.category_id}?q=drone&state=unread"
    r = client.post("/read-all", data=hidden(client.get(url).text, "/read-all"))
    assert [p["id"] for p in list_papers(conn, 1, state="unread")[0]] == [other] and drone != other
    assert "q=drone" in r.headers["location"]


def test_mark_all_read_spares_papers_that_arrive_later(client, conn, add_paper):
    add_paper()
    values = hidden(client.get("/").text, "/read-all")
    late = add_paper(arxiv_id="2612.00002")
    client.post("/read-all", data=values)
    assert [p["id"] for p in list_papers(conn, 1, state="unread")[0]] == [late]


def test_last_check_shown_while_next_run_is_active(client, conn, add_paper):
    finish_run(conn, start_run(conn), 0, None)
    start_run(conn)
    assert "belum pernah" not in client.get("/").text


def test_preview_from_form(client, conn, data_dir):
    r = client.post("/categories/preview", data=form(client))
    assert r.status_code == 200 and (data_dir / "trigger").exists()
    url = re.search(r'hx-get="(/categories/preview/\d+)"', r.text).group(1)
    assert "hx-trigger" in client.get(url).text  # masih menunggu
    conn.execute("UPDATE jobs SET status='done', result=?", (json.dumps({
        "count": 42, "checked": 900, "per_day": 1.4, "semantic": True,
        "papers": [{"title": "<b>Judul</b>", "score": 60, "matched": [], "similarity": 0.6}]}),))
    html = client.get(url).text
    assert "42" in html and "1,4" in html and "&lt;b&gt;Judul" in html and "hx-trigger" not in html
    assert list_categories(conn) == []


def test_preview_of_invalid_form_explains(client):
    r = client.post("/categories/preview", data=form(client, kw_weight=["9", "1"]))
    assert r.status_code == 200 and "Bobot" in r.text and "hx-get" not in r.text


def test_saver_mode_and_meaning_reason_shown(client, conn, add_paper):
    pid = add_paper()
    set_match(conn, pid, add_paper.category_id, MatchResult(60, (), 0.6))
    conn.execute("INSERT INTO settings VALUES ('semantic_error', 'proses model mati')")
    assert "makna mirip" in client.get("/").text
    assert "Mode hemat" in client.get("/settings").text


def test_semantic_switch_saved(client, conn):
    client.post("/categories/new", data=form(client, semantic="1"))
    client.post("/categories/new", data=form(client, name="Tanpa makna"))
    assert [c.semantic for c in list_categories(conn)] == [True, False]


def test_notify_button_toggles_without_stopping_collection(client, conn, add_paper, data_dir):
    cid = add_paper.category_id
    add_paper()
    assert "Notifikasi aktif" in client.get(f"/c/{cid}").text
    r = client.post(f"/categories/{cid}/notify", data={"on": "0"})
    assert (r.status_code, r.headers["location"]) == (303, f"/c/{cid}")
    c = get_category(conn, cid)
    assert (c.notify, c.active) == (False, True)
    html = client.get(f"/c/{cid}").text
    assert "Notifikasi mati" in html and "senyap" in html and "<article" in html
    assert not (data_dir / "trigger").exists()  # tidak perlu mengambil ulang paper
    client.post(f"/categories/{cid}/notify", data={"on": "1"})
    assert get_category(conn, cid).notify is True


def test_new_category_can_start_silent(client, conn):
    client.post("/categories/new", data=form(client))
    client.post("/categories/new", data=form(client, name="Berisik", notify="1"))
    assert {c.name: c.notify for c in list_categories(conn)} == {"Baru": False, "Berisik": True}
    assert re.search(r'name="notify"[^>]*checked', client.get("/categories/new").text)


def test_instant_choice_saved(client, conn):
    client.post("/categories/new", data=form(client, notify="1", notify_instant="1"))
    [c] = list_categories(conn)
    assert (c.notify, c.notify_instant) == (True, True)
    assert re.search(r'value="1" selected', client.get(f"/categories/{c.id}/edit").text)
