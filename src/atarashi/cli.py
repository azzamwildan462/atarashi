import argparse
import getpass
import logging
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime

from .config import Config
from .db import backup, connect, daily_backup

log = logging.getLogger("atarashi")


def main() -> int:
    parser = argparse.ArgumentParser(prog="atarashi")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="ambil paper baru sekali, lalu keluar")
    commands.add_parser("web", help="jalankan web server")
    commands.add_parser("check-model", help="pastikan model makna berjalan di PC ini")
    commands.add_parser("create-superadmin", help="buat akun pertama")
    commands.add_parser("has-superadmin", help="kode keluar 0 jika superadmin sudah ada")
    reset = commands.add_parser("set-password", help="atur ulang password sebuah akun")
    reset.add_argument("username")
    commands.add_parser("backup", help="salin database ke folder backup")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    if args.command == "set-password":
        return _set_password(config, args.username)
    return {"worker": _worker, "web": _web, "backup": _backup, "check-model": _check_model,
            "create-superadmin": _create_superadmin, "has-superadmin": _has_superadmin}[args.command](config)


def _worker(config: Config) -> int:
    import httpx

    from .arxiv import ArxivClient
    from .embedder import Embedder
    from .keyfile import read_key
    from .openalex import OpenAlex, Sources
    from .worker import run_once

    now = datetime.now(UTC)
    with (
        httpx.Client(timeout=30, headers={"User-Agent": "atarashi/0.1"}) as http,
        closing(connect(config.db_path)) as conn,
        Embedder(config.model_dir) as embedder,
    ):
        try:
            daily_backup(config.db_path, config.data_dir / "backup", now)
        except (OSError, sqlite3.Error):
            log.exception("backup harian gagal")  # paper baru tetap diambil
        sources = Sources(ArxivClient(http), OpenAlex(http, read_key(config.openalex_key_path)))
        return run_once(
            conn, sources, now, config.lock_path, embedder, _notifier(config, http)
        )


def _notifier(config: Config, http):
    from .notifier import collect_links, notify
    from .store import set_setting
    from .keyfile import read_key
    from .telegram import Telegram, TelegramError

    token = read_key(config.telegram_token_path)
    if token is None:
        return None

    def run(conn, now: datetime) -> None:
        try:
            telegram = Telegram(http, token)
            collect_links(conn, telegram)
        except TelegramError as e:
            log.warning("telegram: %s", e)
            set_setting(conn, "telegram_error", str(e))
            return
        set_setting(conn, "telegram_error", None)
        notify(conn, telegram, now, config.tz)

    return run


def _check_model(config: Config) -> int:
    from .embedder import Embedder

    with Embedder(config.model_dir) as embedder:
        a, near, far = embedder.embed(
            ["robot path planning", "finding collision-free trajectories", "baking bread"]
        )
    print(f"mirip: {a @ near:.2f}, tidak mirip: {a @ far:.2f}")
    return 0 if a @ near > a @ far + 0.2 else 1


def _web(config: Config) -> int:
    import uvicorn

    from .web.app import create_app

    connect(config.db_path).close()  # migrasi selesai sebelum menerima permintaan
    uvicorn.run(create_app(config), host="0.0.0.0", port=8080, access_log=False)
    return 0


def _backup(config: Config) -> int:
    label = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    print(backup(config.db_path, config.data_dir / "backup", label))
    return 0


def _ask(prompt: str, secret: bool = False) -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    return getpass.getpass(prompt) if secret else input(prompt)


def _with_new_password(action) -> int:
    """Minta password sampai diterima (3 kali di terminal), lalu jalankan `action(password)`."""
    from .auth import MIN_LENGTH, require_valid

    interactive = sys.stdin.isatty()
    for _ in range(3 if interactive else 1):
        password = _ask(f"Password (minimal {MIN_LENGTH} karakter): ", secret=True)
        try:
            require_valid(password)
            if interactive and _ask("Ulangi password: ", secret=True) != password:
                raise ValueError("Password tidak sama")
            action(password)
        except ValueError as e:
            print(e, file=sys.stderr)
            continue
        print("Tersimpan")
        return 0
    return 1


def _create_superadmin(config: Config) -> int:
    from .auth import clean_username, create_user, has_superadmin

    with closing(connect(config.db_path)) as conn:
        if has_superadmin(conn):
            print("Superadmin sudah ada", file=sys.stderr)
            return 1
        try:
            username = clean_username(_ask("Username superadmin: "))
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        return _with_new_password(lambda pw: create_user(conn, username, pw, role="superadmin"))


def _has_superadmin(config: Config) -> int:
    from .auth import has_superadmin

    with closing(connect(config.db_path)) as conn:
        return 0 if has_superadmin(conn) else 1


def _set_password(config: Config, username: str) -> int:
    from .auth import find_user_id, set_password

    with closing(connect(config.db_path)) as conn:
        user_id = find_user_id(conn, username)
        if user_id is None:
            print(f"Akun {username!r} tidak ditemukan", file=sys.stderr)
            return 1
        return _with_new_password(lambda pw: set_password(conn, user_id, pw))


if __name__ == "__main__":
    sys.exit(main())
