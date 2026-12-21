"""Akun, password, dan sesi. Satu akun boleh punya banyak sesi (perangkat)."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .db import transaction
from .store import enqueue, iso, list_categories, now_iso

N, R, P = 2**14, 8, 1
MIN_LENGTH = 10
SESSION_AGE = timedelta(days=30)
SEEN_EVERY = timedelta(minutes=10)
MAX_TOKENS = 20
MAX_FAILURES, FAILURE_WINDOW = 10, timedelta(minutes=15)
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,31}")
_checking = threading.Lock()


class TooManyAttempts(Exception):
    pass


@dataclass(frozen=True)
class Session:
    id: int
    user_id: int
    username: str
    role: str
    csrf: str
    via_token: bool = False  # aplikasi, bukan browser

    @property
    def is_superadmin(self) -> bool:
        return self.role == "superadmin"


# --- password --------------------------------------------------------------

def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P)


def require_valid(password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise ValueError(f"Password minimal {MIN_LENGTH} karakter")


def hash_password(password: str) -> str:
    require_valid(password)
    salt = secrets.token_bytes(16)
    with _checking:
        return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def _matches(password: str, stored: str | None) -> bool:
    salt, _, digest = (stored or "").partition("$")
    # Akun yang tidak ada tetap dihitung, supaya lamanya jawaban tidak membocorkan username.
    computed = _scrypt(password, bytes.fromhex(salt) if digest else b"tanpa-akun")
    return bool(digest) and hmac.compare_digest(computed, bytes.fromhex(digest))


# --- akun ------------------------------------------------------------------

def clean_username(username: str) -> str:
    username = username.strip().lower()
    if not _USERNAME.fullmatch(username):
        raise ValueError("Username 2-32 karakter: huruf, angka, titik, minus, atau garis bawah")
    return username


def create_user(conn: sqlite3.Connection, username: str, password: str, role: str = "member") -> int:
    username = clean_username(username)
    hashed = hash_password(password)
    try:
        return conn.execute(
            "INSERT INTO users (username, password, role, created_at) VALUES (?, ?, ?, ?)",
            (username, hashed, role, now_iso()),
        ).lastrowid
    except sqlite3.IntegrityError as e:
        if "users.role" in str(e):
            raise ValueError("Superadmin sudah ada") from e
        raise ValueError("Username sudah dipakai") from e


def list_users(conn) -> list[dict]:
    return [
        {**dict(r), "active": bool(r["active"])}
        for r in conn.execute(
            "SELECT u.id, u.username, u.role, u.active, u.created_at,"
            " (SELECT count(*) FROM categories WHERE user_id = u.id) AS category_count,"
            " (SELECT max(last_seen) FROM sessions WHERE user_id = u.id) AS last_seen"
            " FROM users u ORDER BY u.role = 'member', u.username"
        )
    ]


def find_user_id(conn, username: str) -> int | None:
    row = conn.execute("SELECT id FROM users WHERE username = ?", (username.strip(),)).fetchone()
    return row["id"] if row else None


def has_superadmin(conn) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE role = 'superadmin'").fetchone() is not None


def set_password(conn, user_id: int, password: str) -> None:
    """Simpan password baru, lalu akhiri semua sesi dan token akun itu."""
    hashed = hash_password(password)
    with transaction(conn):
        conn.execute("UPDATE users SET password = ? WHERE id = ?", (hashed, user_id))
        _revoke_access(conn, user_id)


def _revoke_access(conn, user_id: int) -> None:
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))


def _require_member(conn, user_id: int) -> None:
    row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise LookupError("Akun tidak ditemukan")
    if row["role"] == "superadmin":
        raise ValueError("Akun superadmin tidak bisa dinonaktifkan atau dihapus")


def set_active(conn, user_id: int, active: bool) -> None:
    with transaction(conn):
        _require_member(conn, user_id)
        conn.execute("UPDATE users SET active = ? WHERE id = ?", (active, user_id))
        if active:
            # Susulkan paper yang masuk selama akun nonaktif.
            for category in list_categories(conn, user_id, active_only=True):
                enqueue(conn, "refresh_category", category.id)
        else:
            _revoke_access(conn, user_id)


def delete_user(conn, user_id: int) -> None:
    with transaction(conn):
        _require_member(conn, user_id)
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


# --- masuk -----------------------------------------------------------------

def authenticate(conn, username: str, password: str) -> int | None:
    """Id akun jika cocok. Kegagalan dihitung per username, sehingga akun lain tidak terkunci."""
    username = username.strip().lower()[:64]
    # Satu per satu: tiap scrypt memakai 16 MB, dan hitungan gagal harus sudah tersimpan.
    with _checking:
        cutoff = iso(datetime.now(UTC) - FAILURE_WINDOW)
        conn.execute("DELETE FROM login_failures WHERE at < ?", (cutoff,))
        failures = conn.execute(
            "SELECT count(*) FROM login_failures WHERE username = ?", (username,)
        ).fetchone()[0]
        if failures >= MAX_FAILURES:
            raise TooManyAttempts
        user = conn.execute(
            "SELECT id, password FROM users WHERE username = ? AND active", (username,)
        ).fetchone()
        if _matches(password, user["password"] if user else None):
            conn.execute("DELETE FROM login_failures WHERE username = ?", (username,))
            return user["id"]
        conn.execute("INSERT INTO login_failures VALUES (?, ?)", (username, now_iso()))
        return None


# --- sesi per perangkat ----------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def device_name(user_agent: str) -> str:
    def first(options: list[tuple[str, str]], default: str) -> str:
        return next((name for mark, name in options if mark in user_agent), default)

    browser = first([("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                     ("Firefox/", "Firefox"), ("FxiOS", "Firefox"), ("CriOS", "Chrome"),
                     ("Chrome/", "Chrome"), ("Safari/", "Safari")], "Aplikasi")
    system = first([("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                    ("Windows", "Windows"), ("Mac OS X", "Mac"), ("CrOS", "ChromeOS"),
                    ("Linux", "Linux")], "perangkat lain")
    return f"{browser} di {system}"


def create_session(conn, user_id: int, user_agent: str) -> str:
    token, now = secrets.token_urlsafe(32), now_iso()
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    conn.execute(
        "INSERT INTO sessions (user_id, token_hash, csrf, device, created_at, last_seen, expires_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, _token_hash(token), secrets.token_urlsafe(32), device_name(user_agent),
         now, now, iso(datetime.now(UTC) + SESSION_AGE)),
    )
    return token


def find_session(conn, token: str | None) -> Session | None:
    if not token:
        return None
    now = datetime.now(UTC)
    row = conn.execute(
        "SELECT s.id, s.user_id, s.csrf, s.last_seen, u.username, u.role"
        " FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.token_hash = ? AND s.expires_at > ? AND u.active",
        (_token_hash(token), iso(now)),
    ).fetchone()
    if row is None:
        return None
    if row["last_seen"] < iso(now - SEEN_EVERY):
        conn.execute("UPDATE sessions SET last_seen = ? WHERE id = ?", (iso(now), row["id"]))
    return Session(row["id"], row["user_id"], row["username"], row["role"], row["csrf"])


def list_devices(conn, session: Session) -> list[dict]:
    rows = conn.execute(
        "SELECT id, device AS name, created_at, last_seen FROM sessions"
        " WHERE user_id = ? AND expires_at > ? ORDER BY last_seen DESC, id DESC",
        (session.user_id, now_iso()),
    )
    return [{**dict(r), "current": r["id"] == session.id} for r in rows]


def end_device(conn, session: Session, device_id: int) -> bool:
    """Keluarkan satu perangkat milik akun ini; False jika bukan miliknya."""
    return conn.execute(
        "DELETE FROM sessions WHERE id = ? AND user_id = ?", (device_id, session.user_id)
    ).rowcount > 0


# --- token API -------------------------------------------------------------

def create_token(conn, user_id: int, name: str) -> str:
    """Token untuk aplikasi; hanya hash-nya yang disimpan, jadi tidak bisa dilihat lagi."""
    name = name.strip()
    if not name or len(name) > 80:
        raise ValueError("Nama token wajib diisi, maksimal 80 karakter")
    token = f"atr_{secrets.token_urlsafe(32)}"
    with transaction(conn):
        if len(list_tokens(conn, user_id)) >= MAX_TOKENS:
            raise ValueError(f"Maksimal {MAX_TOKENS} token per akun")
        conn.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, created_at) VALUES (?, ?, ?, ?)",
            (user_id, name, _token_hash(token), now_iso()),
        )
    return token


def find_token(conn, token: str) -> Session | None:
    now = datetime.now(UTC)
    row = conn.execute(
        "SELECT t.id, t.user_id, t.last_used, u.username, u.role"
        " FROM api_tokens t JOIN users u ON u.id = t.user_id WHERE t.token_hash = ? AND u.active",
        (_token_hash(token),),
    ).fetchone()
    if row is None:
        return None
    if (row["last_used"] or "") < iso(now - SEEN_EVERY):
        conn.execute("UPDATE api_tokens SET last_used = ? WHERE id = ?", (iso(now), row["id"]))
    return Session(0, row["user_id"], row["username"], row["role"], "", via_token=True)


def list_tokens(conn, user_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, name, created_at, last_used FROM api_tokens WHERE user_id = ? ORDER BY id DESC", (user_id,)
    )]


def end_token(conn, user_id: int, token_id: int) -> bool:
    return conn.execute(
        "DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, user_id)
    ).rowcount > 0
