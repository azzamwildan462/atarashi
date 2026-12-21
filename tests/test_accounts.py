"""Isolasi antar-akun, peran superadmin, dan sesi banyak perangkat."""
import re

import pytest
from fastapi.testclient import TestClient

from atarashi.auth import create_user
from atarashi.models import MatchResult
from atarashi.store import list_papers, list_categories, mark_source_failed, set_match, upsert_paper
from conftest import PASSWORD, login

ANDROID = "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36"
SECRET = {"name": "Rahasia Budi", "keywords": [{"text": "zebrafish", "weight": 3}]}


@pytest.fixture
def budi(app, conn):
    create_user(conn, "budi", PASSWORD)
    return login(app, conn, "budi")


@pytest.fixture
def budi_category(budi):
    return budi.post("/api/v1/categories", json=SECRET).json()["category"]["id"]


def test_other_accounts_category_is_unreachable(client, budi, budi_category):
    c = budi_category
    assert budi.get(f"/api/v1/categories/{c}").status_code == 200
    assert client.get("/api/v1/categories").json() == []
    for method, path, kwargs in [
        ("GET", f"/api/v1/categories/{c}", {}),
        ("PATCH", f"/api/v1/categories/{c}", {"json": {"name": "Dicuri"}}),
        ("DELETE", f"/api/v1/categories/{c}", {}),
        ("GET", f"/c/{c}", {}),
        ("GET", f"/categories/{c}/edit", {}),
        ("POST", f"/categories/{c}/edit", {"data": {"name": "Dicuri", "kw_text": "x", "kw_weight": "1", "threshold": "50"}}),
        ("POST", f"/categories/{c}/delete", {}),
        ("POST", "/read-all", {"data": {"category_id": str(c), "up_to": "9"}}),
    ]:
        assert client.request(method, path, **kwargs).status_code == 404, (method, path)
    assert budi.get(f"/api/v1/categories/{c}").json()["name"] == "Rahasia Budi"


def test_other_accounts_papers_and_reasons_are_hidden(client, budi, budi_category, conn, paper):
    pid, _ = upsert_paper(conn, paper)
    set_match(conn, pid, budi_category, MatchResult(100, ("zebrafish",)))
    assert len(budi.get("/api/v1/papers").json()["papers"]) == 1
    assert client.get("/api/v1/papers").json()["papers"] == []
    assert client.get("/api/v1/papers", params={"category": budi_category}).json()["papers"] == []
    assert client.get(f"/api/v1/papers/{pid}").status_code == 404
    assert client.patch(f"/api/v1/papers/{pid}/state", json={"saved": True}).status_code == 404
    assert client.post(f"/papers/{pid}/state", data={"saved": "1"}).status_code == 404


def test_shared_paper_has_separate_state_and_reasons(client, budi, budi_category, conn, paper):
    mine = client.post("/api/v1/categories", json={**SECRET, "name": "Punyaku"}).json()["category"]["id"]
    pid, _ = upsert_paper(conn, paper)
    for cid in (mine, budi_category):
        set_match(conn, pid, cid, MatchResult(100, ()))
    client.patch(f"/api/v1/papers/{pid}/state", json={"read": True, "saved": True})
    seen = budi.get(f"/api/v1/papers/{pid}").json()
    assert (seen["read"], seen["saved"]) == (False, False)
    assert [m["name"] for m in seen["matches"]] == ["Rahasia Budi"]


def test_queries_of_others_do_not_leak_in_status(client, budi, budi_category, conn):
    query = 'ti:"zebrafish" OR abs:"zebrafish"'
    mark_source_failed(conn, query, "2020-01-01T00:00:00Z", "putus")
    assert budi.get("/api/v1/status").json()["stale"] is True
    assert client.get("/api/v1/status").json()["sources"] == []
    for path in ("/", "/settings", "/accounts"):
        assert "zebrafish" not in client.get(path).text


def test_refresh_job_of_others_is_hidden(client, budi, budi_category):
    job = budi.patch(f"/api/v1/categories/{budi_category}", json={"threshold": 60}).json()["job_id"]
    assert budi.get(f"/api/v1/jobs/{job}").status_code == 200
    assert client.get(f"/api/v1/jobs/{job}").status_code == 404
    assert client.get("/api/v1/status").json()["pending_jobs"] == 0


def test_two_accounts_can_use_the_same_category_name(client, budi, budi_category):
    assert client.post("/api/v1/categories", json=SECRET).status_code == 201
    assert client.post("/api/v1/categories", json=SECRET).status_code == 422


def test_member_cannot_manage_accounts(budi):
    for method, path in [("GET", "/accounts"), ("POST", "/accounts"), ("POST", "/accounts/1/delete"),
                         ("POST", "/accounts/1/active"), ("POST", "/accounts/1/password"),
                         ("GET", "/api/v1/accounts"), ("POST", "/api/v1/accounts"),
                         ("PATCH", "/api/v1/accounts/1"), ("DELETE", "/api/v1/accounts/1")]:
        assert budi.request(method, path).status_code == 403, (method, path)
    assert 'href="/accounts"' not in budi.get("/").text


def test_superadmin_creates_account_from_page(app, client, conn):
    r = client.post("/accounts", data={"username": " Siti ", "password": PASSWORD})
    assert r.status_code == 303
    assert login(app, conn, "siti").get("/api/v1/me").json() == {"username": "siti", "role": "member"}
    assert "siti" in client.get("/accounts").text


@pytest.mark.parametrize("name,password", [
    ("budi", PASSWORD), ("BUDI", PASSWORD), ("a b", PASSWORD), ("x", PASSWORD), ("siti", "pendek"),
])
def test_bad_account_rejected_with_message(client, budi, name, password):
    r = client.post("/accounts", data={"username": name, "password": password})
    assert r.status_code == 422 and 'role="alert"' in r.text


def test_deactivated_account_is_out_and_not_fetched(app, client, budi, budi_category, conn, anon):
    assert client.post("/accounts/2/active", data={"active": "0"}).status_code == 303
    assert budi.get("/api/v1/me").status_code == 401
    assert anon.post("/login", data={"username": "budi", "password": PASSWORD}).status_code == 401
    assert list_categories(conn, active_only=True) == []
    client.post("/accounts/2/active", data={"active": "1"})
    assert len(login(app, conn, "budi").get("/api/v1/categories").json()) == 1


def test_deleted_account_takes_its_data(client, budi, budi_category, conn):
    assert client.post("/accounts/2/delete").status_code == 303
    assert budi.get("/api/v1/me").status_code == 401
    assert list_categories(conn) == []


def test_superadmin_cannot_lock_themselves_out(client):
    assert client.post("/accounts/1/delete").status_code == 422
    assert client.post("/accounts/1/active", data={"active": "0"}).status_code == 422
    assert client.delete("/api/v1/accounts/1").status_code == 422
    assert client.patch("/api/v1/accounts/1", json={"active": False}).status_code == 422
    assert client.get("/api/v1/me").status_code == 200


def test_password_reset_ends_only_that_accounts_sessions(app, client, budi, conn):
    client.post("/accounts/2/password", data={"password": "sandi-baru-budi"})
    assert budi.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me").status_code == 200
    login(app, conn, "budi", "sandi-baru-budi")


def test_failed_logins_lock_only_that_username(anon, budi):
    for _ in range(10):
        anon.post("/login", data={"username": "budi", "password": "salah-sekali"})
    assert anon.post("/login", data={"username": "BUDI", "password": PASSWORD}).status_code == 429
    assert anon.post("/login", data={"username": "admin", "password": PASSWORD}).status_code == 303


def test_one_account_on_many_devices(app, conn, client):
    phone = login(app, conn, "admin", agent=ANDROID)
    devices = client.get("/api/v1/devices").json()
    assert len(devices) == 2 and [d["current"] for d in devices].count(True) == 1
    other = next(d for d in devices if not d["current"])
    assert other["name"] == "Chrome di Android"
    assert "Chrome di Android" in client.get("/settings").text
    assert client.delete(f"/api/v1/devices/{other['id']}").status_code == 204
    assert phone.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me").status_code == 200


def test_device_of_others_cannot_be_ended(client, budi):
    theirs = budi.get("/api/v1/devices").json()[0]["id"]
    assert client.delete(f"/api/v1/devices/{theirs}").status_code == 404
    assert client.post(f"/settings/devices/{theirs}/end").status_code == 404
    assert budi.get("/api/v1/me").status_code == 200


def test_session_tokens_never_listed(client):
    assert not re.search(r"token|hash|csrf", client.get("/api/v1/devices").text)
    assert not re.search(r"password|\$", client.get("/api/v1/accounts").text)


def test_category_limit_per_account(client):
    for i in range(30):
        assert client.post("/api/v1/categories", json={**SECRET, "name": f"K{i}"}).status_code == 201
    r = client.post("/api/v1/categories", json={**SECRET, "name": "lebih"})
    assert r.status_code == 422 and "30" in r.text


def test_preview_job_is_private(client, budi):
    r = budi.post("/api/v1/categories/preview", json=SECRET)
    assert r.status_code == 202
    job = r.json()["job_id"]
    assert "zebrafish" not in budi.get(f"/api/v1/jobs/{job}").text  # isi filter tidak dikirim balik
    assert client.get(f"/api/v1/jobs/{job}").status_code == 404
    assert client.get(f"/categories/preview/{job}").status_code == 404


def test_notify_of_others_cannot_be_changed(client, budi, budi_category):
    assert client.post(f"/categories/{budi_category}/notify", data={"on": "0"}).status_code == 404
    assert budi.get(f"/api/v1/categories/{budi_category}").json()["notify"] is True
    r = budi.patch(f"/api/v1/categories/{budi_category}", json={"notify": False})
    assert r.json()["category"]["notify"] is False
