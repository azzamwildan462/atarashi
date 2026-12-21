import argparse
import getpass
import logging
import sys
from datetime import UTC, datetime

from .config import Config
from .db import backup, connect


def main() -> int:
    parser = argparse.ArgumentParser(prog="atarashi")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="ambil paper baru sekali, lalu keluar")
    commands.add_parser("web", help="jalankan web server")
    commands.add_parser("set-password", help="atur password web")
    commands.add_parser("has-password", help="kode keluar 0 jika password sudah diatur")
    commands.add_parser("backup", help="salin database ke folder backup")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    return {"worker": _worker, "web": _web, "set-password": _set_password,
            "has-password": _has_password, "backup": _backup}[args.command](config)


def _worker(config: Config) -> int:
    import httpx

    from .arxiv import ArxivClient
    from .worker import run_once

    logging.getLogger("httpx").setLevel(logging.WARNING)
    with httpx.Client(timeout=30, headers={"User-Agent": "atarashi/0.1"}) as http:
        conn = connect(config.db_path)
        try:
            return run_once(conn, ArxivClient(http), datetime.now(UTC), config.lock_path)
        finally:
            conn.close()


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


def _set_password(config: Config) -> int:
    from .auth import MIN_LENGTH, require_valid, set_password

    interactive = sys.stdin.isatty()
    for _ in range(3 if interactive else 1):
        if interactive:
            password = getpass.getpass(f"Password baru (minimal {MIN_LENGTH} karakter): ")
        else:
            password = sys.stdin.readline().rstrip("\n")
        try:
            require_valid(password)
        except ValueError as e:
            print(e, file=sys.stderr)
            continue
        if interactive and getpass.getpass("Ulangi: ") != password:
            print("Password tidak sama", file=sys.stderr)
            continue
        conn = connect(config.db_path)
        try:
            set_password(conn, password)
        finally:
            conn.close()
        print("Password tersimpan")
        return 0
    return 1


def _has_password(config: Config) -> int:
    from .auth import has_password

    conn = connect(config.db_path)
    try:
        return 0 if has_password(conn) else 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
