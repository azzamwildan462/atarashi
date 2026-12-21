import argparse
import logging
import sys
from datetime import UTC, datetime

from .config import Config
from .db import connect


def main() -> int:
    parser = argparse.ArgumentParser(prog="atarashi")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="ambil paper baru sekali, lalu keluar")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    return {"worker": _worker}[args.command](config)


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


if __name__ == "__main__":
    sys.exit(main())
