"""Siapa dikabari tentang apa, dan kapan."""
import logging
import secrets
from datetime import UTC, datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from . import store
from .db import transaction
from .store import iso, now_iso
from .telegram import Telegram, TelegramError

LINK_AGE = timedelta(minutes=15)
MAX_AGE = timedelta(days=7)
DIGEST_SIZE = 10
INSTANT_PER_DAY = 5
TITLE_LENGTH = 200  # sepuluh judul dan nama kategori tetap di bawah batas 4096 karakter

log = logging.getLogger("atarashi.notifier")


# --- menghubungkan akun ----------------------------------------------------

def start_link(conn, user_id: int) -> str:
    code = secrets.token_urlsafe(16)
    conn.execute(
        "INSERT INTO telegram_links (user_id, code, code_expires) VALUES (?1, ?2, ?3)"
        " ON CONFLICT DO UPDATE SET code = ?2, code_expires = ?3",
        (user_id, code, iso(datetime.now(UTC) + LINK_AGE)),
    )
    return code


def get_link(conn, user_id: int) -> dict:
    row = conn.execute("SELECT * FROM telegram_links WHERE user_id = ?", (user_id,)).fetchone()
    link = dict(row) if row else {"chat_id": None, "code": None, "digest_hour": 7, "error": None}
    if link["code"] and link["code_expires"] <= now_iso():
        link["code"] = None
    return link


def set_digest_hour(conn, user_id: int, hour: int) -> None:
    conn.execute("UPDATE telegram_links SET digest_hour = ? WHERE user_id = ?", (hour, user_id))


def unlink(conn, user_id: int | None = None, error: str | None = None) -> None:
    """Putuskan satu akun, atau semua akun jika `user_id` kosong."""
    conn.execute(
        "UPDATE telegram_links SET chat_id = NULL, code = NULL, error = ?1"
        " WHERE ?2 IS NULL OR user_id = ?2", (error, user_id),
    )


def use_bot(conn, username: str) -> None:
    store.set_setting(conn, "telegram_error", None)
    if store.get_setting(conn, "telegram_bot") != username:
        unlink(conn, error="Bot diganti. Hubungkan lagi.")
        store.set_setting(conn, "telegram_offset", None)
        store.set_setting(conn, "telegram_bot", username)


def collect_links(conn, telegram: Telegram) -> None:
    """Baca pesan `/start <kode>` yang masuk ke bot dan hubungkan akunnya."""
    offset = int(store.get_setting(conn, "telegram_offset") or 0)
    while updates := telegram.updates(offset):
        for update in updates:
            offset = max(offset, update["update_id"] + 1)
            _accept(conn, telegram, update.get("message") or {})
        store.set_setting(conn, "telegram_offset", str(offset))


def _accept(conn, telegram: Telegram, message: dict) -> None:
    chat, words = message.get("chat") or {}, str(message.get("text", "")).split()
    if chat.get("type") != "private" or len(words) != 2 or words[0] != "/start":
        return
    row = conn.execute(
        "UPDATE telegram_links SET chat_id = ?, linked_at = ?, code = NULL, code_expires = NULL,"
        " last_digest = NULL, error = NULL WHERE code = ? AND code_expires > ? RETURNING user_id",
        (chat["id"], now_iso(), words[1], now_iso()),
    ).fetchall()
    if not row:
        return
    name = conn.execute("SELECT username FROM users WHERE id = ?", (row[0][0],)).fetchone()[0]
    try:
        send(conn, telegram, row[0][0], f"Terhubung dengan akun <b>{escape(name)}</b> di Atarashi.")
    except TelegramError as e:
        log.warning("konfirmasi gagal: %s", e)


def send(conn, telegram: Telegram, user_id: int, html: str) -> None:
    """Kirim ke chat akun ini; hasilnya tercatat supaya terlihat di Pengaturan."""
    chat_id = get_link(conn, user_id)["chat_id"]
    if chat_id is None:
        raise TelegramError("Telegram belum terhubung")
    try:
        telegram.send(chat_id, html)
    except TelegramError as e:
        if e.unreachable:
            unlink(conn, user_id, str(e))
        else:
            conn.execute("UPDATE telegram_links SET error = ? WHERE user_id = ?", (str(e), user_id))
        raise
    conn.execute("UPDATE telegram_links SET error = NULL WHERE user_id = ?", (user_id,))


# --- mengirim kabar --------------------------------------------------------

def notify(conn, telegram: Telegram, now: datetime, tz: str) -> None:
    links = conn.execute(
        "SELECT l.* FROM telegram_links l JOIN users u ON u.id = l.user_id"
        " WHERE u.active AND l.chat_id IS NOT NULL ORDER BY l.user_id"
    ).fetchall()
    for link in links:
        try:
            _notify_user(conn, telegram, link, now, now.astimezone(ZoneInfo(tz)))
        except TelegramError as e:
            log.warning("kabar untuk akun %d gagal, dicoba lagi nanti: %s", link["user_id"], e)


def _notify_user(conn, telegram, link, now: datetime, local: datetime) -> None:
    user_id = link["user_id"]
    _alert_sources(conn, telegram, user_id, now)

    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    used = conn.execute(
        "SELECT count(*) FROM notifications WHERE user_id = ? AND instant AND sent_at >= ?",
        (user_id, iso(midnight)),
    ).fetchone()[0]
    instant = [p for p in _pending(conn, link, now) if p["instant"]]
    for paper in instant[: max(0, INSTANT_PER_DAY - used)]:
        send(conn, telegram, user_id, f"{_line(paper)}\n{escape(paper['category'])}")
        _record(conn, user_id, [paper], now, instant=True)

    due = local.replace(hour=link["digest_hour"], minute=0, second=0, microsecond=0)
    if local < due or (link["last_digest"] or link["linked_at"]) >= iso(due):
        return
    papers = _pending(conn, link, now)
    if papers:
        send(conn, telegram, user_id, _digest(papers))
    with transaction(conn):
        _record(conn, user_id, papers, now, instant=False)
        conn.execute(
            "UPDATE telegram_links SET last_digest = ? WHERE user_id = ?", (iso(now), user_id)
        )


def _pending(conn, link, now: datetime) -> list[dict]:
    """Paper baru yang belum dikabarkan, skor tertinggi dulu, masing-masing sekali."""
    rows = conn.execute(
        "SELECT p.id, p.title, p.url, c.name AS category, c.notify_instant AS instant, m.score"
        " FROM matches m JOIN categories c ON c.id = m.category_id JOIN papers p ON p.id = m.paper_id"
        " LEFT JOIN paper_states s ON s.paper_id = p.id AND s.user_id = c.user_id"
        " LEFT JOIN notifications n ON n.paper_id = p.id AND n.user_id = c.user_id"
        " WHERE c.user_id = ? AND c.active AND COALESCE(s.read, 0) = 0 AND n.paper_id IS NULL"
        " AND p.fresh_at >= max(c.notify_since, ?, ?)"  # notify_since kosong = tidak pernah lolos
        " ORDER BY m.score DESC, p.id DESC, c.name",
        (link["user_id"], link["linked_at"], iso(now - MAX_AGE)),
    )
    papers: dict[int, dict] = {}
    for row in rows:
        paper = papers.setdefault(row["id"], dict(row))
        paper["instant"] = paper["instant"] or row["instant"]
    return list(papers.values())


def _record(conn, user_id: int, papers: list[dict], now: datetime, instant: bool) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO notifications VALUES (?, ?, ?, ?)",
        [(user_id, p["id"], instant, iso(now)) for p in papers],
    )


def _line(paper: dict) -> str:
    title = paper["title"]
    if len(title) > TITLE_LENGTH:
        title = title[: TITLE_LENGTH - 1] + "…"
    return f'<a href="{escape(paper["url"])}">{escape(title, quote=False)}</a> (skor {paper["score"]})'


def _digest(papers: list[dict]) -> str:
    groups: dict[str, list[str]] = {}
    for paper in papers[:DIGEST_SIZE]:
        groups.setdefault(paper["category"], []).append(f"• {_line(paper)}")
    parts = [f"<b>{len(papers)} paper baru</b>"]
    parts += [f"<b>{escape(name)}</b>\n" + "\n".join(lines) for name, lines in groups.items()]
    if len(papers) > DIGEST_SIZE:
        parts.append(f"+{len(papers) - DIGEST_SIZE} lainnya di web")
    return "\n\n".join(parts)


def _alert_sources(conn, telegram, user_id: int, now: datetime) -> None:
    told = {r[0] for r in conn.execute("SELECT query FROM source_alerts WHERE user_id = ?", (user_id,))}
    failing = [q for q in store.stale_queries(conn, user_id, now) if q not in told]
    if not failing:
        return
    send(conn, telegram, user_id,
         f"{len(failing)} sumber belum berhasil dicek lebih dari 24 jam. Lihat Pengaturan di Atarashi.")
    conn.executemany("INSERT INTO source_alerts VALUES (?, ?)", [(user_id, q) for q in failing])
