import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from atarashi.auth import create_user
from atarashi.models import MatchResult
from atarashi.notifier import collect_links, notify, start_link
from atarashi.store import (
    iso, mark_source_failed, mark_source_ok, save_category, set_match, set_notify, set_state,
    upsert_paper,
)
from atarashi.telegram import Telegram, TelegramError
from atarashi.worker import run_once
from conftest import PASSWORD, login
from test_worker import FakeArxiv

TOKEN = "123456:RAHASIA-token_bot"
TZ = "Asia/Jakarta"
MORNING = datetime(2026, 12, 22, 1, 0, tzinfo=UTC)  # 08.00 WIB
NIGHT = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)   # 03.00 WIB


class Bot:
    """Server Telegram tiruan."""

    def __init__(self):
        self.sent, self.updates, self.fail = [], [], None

    def __call__(self, request):
        method = request.url.path.rsplit("/", 1)[1]
        body = json.loads(request.content or b"{}")
        if TOKEN not in request.url.path:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "uji_bot"}})
        if method == "getUpdates":
            left = [u for u in self.updates if u["update_id"] >= body.get("offset", 0)]
            return httpx.Response(200, json={"ok": True, "result": left})
        if self.fail:
            return self.fail
        self.sent.append(body)
        return httpx.Response(200, json={"ok": True, "result": {}})

    def says(self, text, chat=555, kind="private"):
        self.updates.append({"update_id": len(self.updates) + 1,
                             "message": {"text": text, "chat": {"id": chat, "type": kind}}})


@pytest.fixture
def bot():
    return Bot()


@pytest.fixture
def telegram(bot):
    return Telegram(httpx.Client(transport=httpx.MockTransport(bot)), TOKEN)


@pytest.fixture
def linked(conn):
    def link(user_id=1, chat=555, at="2026-12-01T00:00:00Z"):
        conn.execute("INSERT INTO telegram_links (user_id, chat_id, linked_at) VALUES (?, ?, ?)",
                     (user_id, chat, at))
    link()
    return link


@pytest.fixture
def make(conn, category):
    def cat(name="Motion Planning", **changes):
        cid = save_category(conn, replace(category, name=name, **changes))
        conn.execute("UPDATE categories SET notify_since = '2026-12-01T00:00:00Z' WHERE notify_since IS NOT NULL")
        return cid
    return cat


@pytest.fixture
def arrive(conn, paper):
    def add(n, *categories, score=80, title=None, fresh="2026-12-21T10:00:00Z"):
        p = replace(paper, arxiv_id=f"2612.{n:05d}", title=title or f"Paper {n}")
        pid, _ = upsert_paper(conn, p, fresh)
        for c in categories:
            set_match(conn, pid, c, MatchResult(score, ("motion planning",)))
        return pid
    return add


# --- rangkuman -------------------------------------------------------------

def test_digest_once_after_the_hour(conn, bot, telegram, linked, make, arrive):
    arrive(1, make())
    notify(conn, telegram, NIGHT, TZ)
    assert bot.sent == []
    notify(conn, telegram, MORNING, TZ)
    notify(conn, telegram, MORNING + timedelta(hours=1), TZ)
    assert len(bot.sent) == 1 and bot.sent[0]["chat_id"] == 555
    assert "Paper 1" in bot.sent[0]["text"] and "Motion Planning" in bot.sent[0]["text"]


def test_nothing_new_means_no_message(conn, bot, telegram, linked, make):
    make()
    notify(conn, telegram, MORNING, TZ)
    assert bot.sent == []


def test_digest_top_ten_and_rest_counted_not_repeated(conn, bot, telegram, linked, make, arrive):
    c = make()
    for i in range(13):
        arrive(i, c, score=50 + i, title=f"Judul-{i:02d}.")
    notify(conn, telegram, MORNING, TZ)
    text = bot.sent[0]["text"]
    assert "Judul-12." in text and "Judul-02." not in text and "+3 lainnya" in text
    notify(conn, telegram, MORNING + timedelta(days=1), TZ)
    assert len(bot.sent) == 1


def test_paper_in_two_categories_appears_once(conn, bot, telegram, linked, make, arrive):
    arrive(1, make("A"), make("B"))
    notify(conn, telegram, MORNING, TZ)
    assert bot.sent[0]["text"].count("Paper 1") == 1


def test_longest_digest_fits_telegram_limit(conn, bot, telegram, linked, make, arrive):
    for i in range(10):
        arrive(i, make(f"{i}" * 80), title="<&" * 400)
    notify(conn, telegram, MORNING, TZ)
    assert len(bot.sent[0]["text"]) < 20000  # entity dihitung setelah diurai
    import html, re
    assert len(html.unescape(re.sub(r"<[^>]+>", "", bot.sent[0]["text"]))) <= 4096


def test_html_in_title_is_escaped(conn, bot, telegram, linked, make, arrive):
    arrive(1, make(), title="<b>x</b> & y")
    notify(conn, telegram, MORNING, TZ)
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in bot.sent[0]["text"]


# --- siapa dan apa yang dikabarkan -----------------------------------------

def test_silent_read_old_and_backfilled_papers_are_skipped(conn, bot, telegram, linked, make, arrive):
    c = make()
    arrive(1, make("Senyap", notify=False))
    arrive(2, make("Jeda", active=False))
    set_state(conn, 1, arrive(3, c), read=True)
    arrive(4, c, fresh=None)                       # isian awal 30 hari
    arrive(5, c, fresh="2026-11-30T00:00:00Z")     # sebelum notifikasi menyala
    arrive(6, c, fresh="2026-12-10T00:00:00Z")     # lebih dari 7 hari
    notify(conn, telegram, MORNING, TZ)
    assert bot.sent == []


def test_switching_on_does_not_send_what_came_while_silent(conn, bot, telegram, linked, make, arrive):
    c = make(notify=False)
    arrive(1, c)
    set_notify(conn, 1, c, True)
    conn.execute("UPDATE categories SET notify_since = '2026-12-21T12:00:00Z'")
    arrive(2, c, fresh="2026-12-21T13:00:00Z")
    notify(conn, telegram, MORNING, TZ)
    assert "Paper 2" in bot.sent[0]["text"] and "Paper 1" not in bot.sent[0]["text"]


def test_accounts_only_get_their_own(conn, bot, telegram, linked, make, arrive):
    other = create_user(conn, "budi", PASSWORD)
    linked(other, 777)
    arrive(1, make())
    arrive(2, make("Punya Budi", user_id=other))
    notify(conn, telegram, MORNING, TZ)
    texts = {m["chat_id"]: m["text"] for m in bot.sent}
    assert "Paper 1" in texts[555] and "Paper 2" not in texts[555]
    assert "Paper 2" in texts[777] and "Paper 1" not in texts[777]


def test_inactive_account_gets_nothing(conn, bot, telegram, linked, make, arrive):
    arrive(1, make())
    conn.execute("UPDATE users SET active = 0")
    notify(conn, telegram, MORNING, TZ)
    assert bot.sent == []


def test_only_regular_checks_count_as_fresh(conn, paper, category, tmp_path):
    save_category(conn, category)
    now = datetime(2026, 12, 21, 12, tzinfo=UTC)
    run_once(conn, FakeArxiv({"cat:cs.RO": [[paper]]}), now, tmp_path / "l")
    later = replace(paper, arxiv_id="2612.00002")
    run_once(conn, FakeArxiv({"cat:cs.RO": [[paper, later]]}), now + timedelta(hours=1), tmp_path / "l")
    fresh = dict(map(tuple, conn.execute("SELECT arxiv_id, fresh_at FROM papers")))
    assert fresh == {"2612.00001": None, "2612.00002": iso(now + timedelta(hours=1))}


# --- langsung --------------------------------------------------------------

def test_instant_category_sends_at_night_five_per_day(conn, bot, telegram, linked, make, arrive):
    c = make(notify_instant=True)
    for i in range(7):
        arrive(i, c, score=60 + i)
    notify(conn, telegram, NIGHT, TZ)
    notify(conn, telegram, NIGHT + timedelta(hours=1), TZ)
    assert len(bot.sent) == 5 and "Paper 6" in bot.sent[0]["text"]
    notify(conn, telegram, MORNING, TZ)  # sisanya masuk rangkuman
    assert len(bot.sent) == 6 and "Paper 0" in bot.sent[5]["text"] and "Paper 1" in bot.sent[5]["text"]


# --- gangguan --------------------------------------------------------------

@pytest.mark.parametrize("failure", [
    httpx.Response(500, json={}), httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 9}}),
])
def test_failed_digest_is_retried_later(conn, bot, telegram, linked, make, arrive, failure):
    arrive(1, make())
    bot.fail = failure
    notify(conn, telegram, MORNING, TZ)
    bot.fail = None
    notify(conn, telegram, MORNING + timedelta(hours=1), TZ)
    assert len(bot.sent) == 1
    assert conn.execute("SELECT error FROM telegram_links").fetchone()[0] is None


def test_blocked_bot_unlinks_and_explains(conn, bot, telegram, linked, make, arrive):
    arrive(1, make())
    bot.fail = httpx.Response(403, json={"ok": False, "description": "Forbidden: bot was blocked by the user"})
    notify(conn, telegram, MORNING, TZ)
    chat, error = conn.execute("SELECT chat_id, error FROM telegram_links").fetchone()
    assert chat is None and "diblokir" in error


def test_failing_source_reported_once_per_incident(conn, bot, telegram, linked, make):
    make()
    query = "cat:cs.RO"
    mark_source_failed(conn, query, "2020-01-01T00:00:00Z", "putus")
    notify(conn, telegram, NIGHT, TZ)
    notify(conn, telegram, NIGHT, TZ)
    assert len(bot.sent) == 1 and "belum berhasil" in bot.sent[0]["text"]
    mark_source_ok(conn, query, iso(datetime.now(UTC)))
    notify(conn, telegram, NIGHT, TZ)
    conn.execute("UPDATE source_state SET last_success = '2020-01-01T00:00:00Z'")
    notify(conn, telegram, NIGHT, TZ)
    assert len(bot.sent) == 2


def test_token_never_in_errors_or_logs(caplog):
    def boom(request):
        raise httpx.ConnectError(f"gagal {request.url}")

    caplog.set_level(logging.DEBUG)
    t = Telegram(httpx.Client(transport=httpx.MockTransport(boom)), TOKEN)
    with pytest.raises(TelegramError) as e:
        t.send(1, "x")
    assert "RAHASIA" not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__
    ok = Telegram(httpx.Client(transport=httpx.MockTransport(Bot())), TOKEN)
    ok.send(1, "x")
    assert "RAHASIA" not in caplog.text


# --- menghubungkan ---------------------------------------------------------

def test_link_by_code(conn, bot, telegram):
    bot.says("/start salah")
    bot.says(f"/start {start_link(conn, 1)}", chat=42)
    collect_links(conn, telegram)
    assert conn.execute("SELECT chat_id, code FROM telegram_links").fetchone()[:] == (42, None)
    assert "admin" in bot.sent[-1]["text"]
    bot.says("/start ulang")
    collect_links(conn, telegram)
    assert len(bot.sent) == 1  # pesan lama tidak diproses lagi


def test_expired_code_and_group_chat_rejected(conn, bot, telegram):
    code = start_link(conn, 1)
    bot.says(f"/start {code}", kind="group")
    collect_links(conn, telegram)
    conn.execute("UPDATE telegram_links SET code_expires = '2020-01-01T00:00:00Z'")
    bot.says(f"/start {code}")
    collect_links(conn, telegram)
    assert conn.execute("SELECT chat_id FROM telegram_links").fetchone()[0] is None


@pytest.fixture
def web(app, client, bot):
    app.state.telegram_transport = httpx.MockTransport(bot)
    return client


def test_superadmin_sets_token(web, data_dir, conn):
    bad = web.post("/accounts/telegram", data={"token": "999:salah"})
    assert bad.status_code == 422 and not (data_dir / "telegram-token").exists()
    assert web.post("/accounts/telegram", data={"token": f" {TOKEN} "}).status_code == 303
    file = data_dir / "telegram-token"
    assert file.read_text() == TOKEN and file.stat().st_mode & 0o777 == 0o600
    for path in ("/accounts", "/settings"):
        assert "RAHASIA" not in web.get(path).text
    assert "uji_bot" in web.get("/accounts").text
    assert "RAHASIA" not in "".join(conn.iterdump())
    web.post("/accounts/telegram/remove")
    assert not file.exists()


def test_member_cannot_touch_bot(app, web, conn):
    create_user(conn, "budi", PASSWORD)
    budi = login(app, conn, "budi")
    assert budi.post("/accounts/telegram", data={"token": TOKEN}).status_code == 403
    assert budi.post("/accounts/telegram/remove").status_code == 403


def test_link_flow_from_settings(web, bot, conn):
    assert "Superadmin" in web.get("/settings").text or "Akun" in web.get("/settings").text
    web.post("/accounts/telegram", data={"token": TOKEN})
    web.post("/settings/telegram/start")
    html = web.get("/settings").text
    code = html.split("https://t.me/uji_bot?start=")[1].split('"')[0]
    assert "belum" in web.post("/settings/telegram/check").text
    bot.says(f"/start {code}")
    assert web.post("/settings/telegram/check").status_code == 303
    assert "Telegram terhubung" in web.get("/settings").text
    web.post("/settings/telegram/hour", data={"hour": "21"})
    assert conn.execute("SELECT digest_hour FROM telegram_links").fetchone()[0] == 21
    assert web.post("/settings/telegram/hour", data={"hour": "24"}).status_code == 422
    n = len(bot.sent)
    assert web.post("/settings/telegram/test").status_code == 303 and len(bot.sent) == n + 1
    web.post("/settings/telegram/unlink")
    assert "Telegram terhubung" not in web.get("/settings").text


def test_telegram_outage_shows_message(web, bot, conn, linked):
    web.post("/accounts/telegram", data={"token": TOKEN})
    bot.fail = httpx.Response(500, json={})
    r = web.post("/settings/telegram/test")
    assert r.status_code == 502 and 'role="alert"' in r.text


def test_paper_first_seen_by_another_categorys_backfill_is_still_new(conn, paper, category, tmp_path):
    """Kategori B baru dibuat dan mengisi 30 hari; paper hari ini tetap baru bagi kategori A."""
    a = FakeArxiv({"cat:cs.RO": [[]]})
    save_category(conn, category)
    now = datetime(2026, 12, 21, 12, tzinfo=UTC)
    run_once(conn, a, now, tmp_path / "l")
    save_category(conn, replace(category, name="B", arxiv_fields=("cs.AI",)))
    both = {"cat:cs.AI": [[paper]], "cat:cs.RO": [[paper]]}
    run_once(conn, FakeArxiv({"cat:cs.AI": [[paper]]}), now + timedelta(minutes=5), tmp_path / "l")
    assert conn.execute("SELECT fresh_at FROM papers").fetchone()[0] is None
    run_once(conn, FakeArxiv(both), now + timedelta(hours=1), tmp_path / "l")
    assert conn.execute("SELECT fresh_at FROM papers").fetchone()[0] == iso(now + timedelta(hours=1))


def test_new_bot_requires_linking_again(web, bot, conn, linked):
    web.post("/accounts/telegram", data={"token": TOKEN})
    conn.execute("UPDATE settings SET value = 'bot_lama' WHERE key = 'telegram_bot'")
    web.post("/accounts/telegram", data={"token": TOKEN})
    assert conn.execute("SELECT chat_id FROM telegram_links").fetchone()[0] is None


def test_worker_survives_telegram_failure(conn, bot, telegram, linked, make, arrive, tmp_path):
    arrive(1, make())
    bot.fail = httpx.Response(500, json={})
    hook = lambda c, now: notify(c, telegram, now, TZ)
    assert run_once(conn, FakeArxiv(), MORNING, tmp_path / "l", notifier=hook) == 0
    bot.fail = None
    assert run_once(conn, FakeArxiv(), MORNING + timedelta(hours=1), tmp_path / "l", notifier=hook) == 0
    assert len(bot.sent) == 1


def test_rejected_token_is_visible_to_superadmin(web, bot, conn, data_dir):
    from atarashi.cli import _notifier
    from atarashi.config import Config

    http, config = httpx.Client(transport=httpx.MockTransport(bot)), Config(data_dir=data_dir)
    web.post("/accounts/telegram", data={"token": TOKEN})
    (data_dir / "telegram-token").write_text("999:dicabut")
    _notifier(config, http)(conn, MORNING)
    assert "Token bot ditolak" in web.get("/accounts").text
    web.post("/accounts/telegram", data={"token": TOKEN})
    _notifier(config, http)(conn, MORNING)
    assert "Token bot ditolak" not in web.get("/accounts").text
