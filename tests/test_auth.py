from concurrent.futures import ThreadPoolExecutor

import pytest

from atarashi.auth import set_password
from conftest import PASSWORD


def test_short_password_rejected(conn):
    with pytest.raises(ValueError):
        set_password(conn, 1, "pendek")


def test_password_and_token_not_stored_plain(client, data_dir):
    raw = b"".join(p.read_bytes() for p in data_dir.glob("atarashi.db*"))
    assert PASSWORD.encode() not in raw
    assert client.cookies["session"].encode() not in raw


def test_wrong_password_gets_no_session(anon):
    r = anon.post("/login", data={"username": "admin", "password": "salah-sekali"})
    assert r.status_code == 401 and "session" not in anon.cookies


def test_cookie_flags(anon):
    header = anon.post("/login", data={"username": "admin", "password": PASSWORD}).headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=lax" in header


def test_eleventh_login_attempt_is_429(anon):
    for _ in range(10):
        assert anon.post("/login", data={"username": "admin", "password": "salah-sekali"}).status_code == 401
    assert anon.post("/login", data={"username": "admin", "password": PASSWORD}).status_code == 429


def test_old_failures_do_not_lock(anon, conn):
    for _ in range(10):
        anon.post("/login", data={"username": "admin", "password": "salah-sekali"})
    conn.execute("UPDATE login_failures SET at = '2020-01-01T00:00:00Z'")
    assert anon.post("/login", data={"username": "admin", "password": PASSWORD}).status_code == 303


def test_changing_password_ends_sessions(client, conn):
    assert client.get("/api/v1/status").status_code == 200
    set_password(conn, 1, "rahasia-yang-baru")
    assert client.get("/api/v1/status").status_code == 401


def test_expired_session_rejected(client, conn):
    conn.execute("UPDATE sessions SET expires_at = '2020-01-01T00:00:00Z'")
    assert client.get("/api/v1/status").status_code == 401


def test_logout_ends_session(client):
    assert client.post("/logout").status_code == 303
    assert client.get("/api/v1/status").status_code == 401


def test_login_without_any_account(anon, conn):
    conn.execute("DELETE FROM users")
    assert anon.post("/login", data={"username": "admin", "password": ""}).status_code in (401, 422)
    assert anon.post("/login", data={"username": "admin", "password": "apa-saja-deh"}).status_code == 401


def test_parallel_guesses_cannot_pass_the_limit(anon):
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(
            lambda _: anon.post("/login", data={"username": "admin", "password": "salah-sekali"}).status_code, range(20)
        ))
    assert sorted(codes) == [401] * 10 + [429] * 10
