import json
import re

import pytest
from fastapi.testclient import TestClient

from atarashi.auth import create_token, create_user, set_active, set_password
from conftest import PASSWORD, login


@pytest.fixture
def phone(app, conn):
    """Klien tanpa cookie, seperti aplikasi Android."""
    c = TestClient(app, follow_redirects=False)
    c.headers["Authorization"] = f"Bearer {create_token(conn, 1, 'HP')}"
    return c


def test_token_works_on_api_without_csrf(phone):
    assert phone.get("/api/v1/me").json()["username"] == "admin"
    body = {"name": "Dari HP", "keywords": [{"text": "robot", "weight": 3}]}
    assert phone.post("/api/v1/categories", json=body).status_code == 201


def test_token_is_api_only_and_cannot_manage(phone, conn):
    assert phone.get("/").status_code == 303 and phone.get("/settings").status_code == 303
    assert phone.get("/api/v1/accounts").status_code == 403
    assert phone.delete("/api/v1/devices/1").status_code == 403


def test_bad_token_never_falls_back_to_cookie(client):
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer salah"}).status_code == 401
    assert client.get("/api/v1/me").status_code == 200


def test_created_once_stored_hashed_and_revoked(app, client, conn):
    r = client.post("/settings/tokens", data={"name": "Pixel <8>"})
    token = re.search(r"atr_[\w-]{40,}", r.text)[0]
    assert r.headers["cache-control"] == "no-store" and "Pixel &lt;8&gt;" in r.text
    assert token not in client.get("/settings").text and token not in "".join(conn.iterdump())
    phone = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert phone.get("/api/v1/me").status_code == 200
    token_id = conn.execute("SELECT id FROM api_tokens").fetchone()[0]
    assert client.post(f"/settings/tokens/{token_id}/end").status_code == 303
    assert phone.get("/api/v1/me").status_code == 401


def test_name_and_count_are_limited(client, conn):
    assert client.post("/settings/tokens", data={"name": "  "}).status_code == 422
    for i in range(20):
        create_token(conn, 1, f"t{i}")
    assert client.post("/settings/tokens", data={"name": "lebih"}).status_code == 422


def test_others_cannot_revoke_and_password_change_revokes(app, conn, phone):
    budi = create_user(conn, "budi", PASSWORD)
    assert login(app, conn, "budi").post("/settings/tokens/1/end").status_code == 404
    create_token(conn, budi, "x")
    set_active(conn, budi, False)
    assert conn.execute("SELECT count(*) FROM api_tokens").fetchone()[0] == 1
    set_password(conn, 1, "password-baru-sekali")
    assert phone.get("/api/v1/me").status_code == 401


def test_app_manifest(anon):
    page = anon.get("/login").text
    link = re.search(r'rel="manifest" href="([^"]+)"', page)[1]
    r = anon.get(link)
    manifest = json.loads(r.text)
    assert "manifest+json" in r.headers["content-type"] and manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        size = int(icon["sizes"].split("x")[0])
        png = anon.get(icon["src"]).content
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(png[16:20], "big") == size
