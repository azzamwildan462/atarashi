import hashlib
import hmac
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .db import transaction
from .store import iso, now_iso

N, R, P = 2**14, 8, 1
MIN_LENGTH = 10
SESSION_AGE = timedelta(days=30)
MAX_FAILURES, FAILURE_WINDOW = 10, timedelta(minutes=15)
_checking = threading.Lock()


class TooManyAttempts(Exception):
    pass


@dataclass(frozen=True)
class Session:
    token_hash: str
    csrf: str


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_valid(password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise ValueError(f"Password minimal {MIN_LENGTH} karakter")


def has_password(conn) -> bool:
    return conn.execute("SELECT 1 FROM settings WHERE key = 'password'").fetchone() is not None


def set_password(conn: sqlite3.Connection, password: str) -> None:
    """Simpan password baru dan akhiri semua sesi lama."""
    require_valid(password)
    salt = secrets.token_bytes(16)
    value = f"{salt.hex()}${_scrypt(password, salt).hex()}"
    with transaction(conn):
        conn.execute(
            "INSERT INTO settings VALUES ('password', ?)"
            " ON CONFLICT DO UPDATE SET value = excluded.value", (value,),
        )
        conn.execute("DELETE FROM sessions")


def check_password(conn, password: str) -> bool:
    """Cocokkan password; kegagalan dihitung dan dibatasi."""
    # Satu per satu: tiap scrypt memakai 16 MB, dan hitungan gagal harus sudah tersimpan.
    with _checking:
        return _check_password(conn, password)


def _check_password(conn, password: str) -> bool:
    cutoff = iso(datetime.now(UTC) - FAILURE_WINDOW)
    conn.execute("DELETE FROM login_failures WHERE at < ?", (cutoff,))
    if conn.execute("SELECT count(*) FROM login_failures").fetchone()[0] >= MAX_FAILURES:
        raise TooManyAttempts
    row = conn.execute("SELECT value FROM settings WHERE key = 'password'").fetchone()
    if row:
        salt, expected = (bytes.fromhex(part) for part in row["value"].split("$"))
        if hmac.compare_digest(_scrypt(password, salt), expected):
            conn.execute("DELETE FROM login_failures")
            return True
    conn.execute("INSERT INTO login_failures VALUES (?)", (now_iso(),))
    return False


def create_session(conn) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso(),))
    conn.execute(
        "INSERT INTO sessions VALUES (?, ?, ?)",
        (_token_hash(token), secrets.token_urlsafe(32), iso(datetime.now(UTC) + SESSION_AGE)),
    )
    return token


def find_session(conn, token: str | None) -> Session | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT token_hash, csrf FROM sessions WHERE token_hash = ? AND expires_at > ?",
        (_token_hash(token), now_iso()),
    ).fetchone()
    return Session(**dict(row)) if row else None


def end_session(conn, session: Session) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (session.token_hash,))
