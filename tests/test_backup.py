import sqlite3
from datetime import UTC, datetime, timedelta

from atarashi.db import backup, daily_backup
from atarashi.store import upsert_paper


def test_backup_is_complete_and_keeps_seven(conn, paper, data_dir):
    upsert_paper(conn, paper)
    for i in range(9):
        last = backup(data_dir / "atarashi.db", data_dir / "backup", f"2026-12-{i + 1:02d}")
    files = sorted(p.name for p in (data_dir / "backup").iterdir())
    assert len(files) == 7 and files[0] == "atarashi-2026-12-03.db"
    copy = sqlite3.connect(last)
    assert copy.execute("SELECT count(*) FROM papers").fetchone()[0] == 1
    copy.close()


def test_daily_backup_once_per_day(conn, data_dir):
    source, folder = data_dir / "atarashi.db", data_dir / "backup"
    day = datetime(2026, 12, 21, 3, tzinfo=UTC)
    for moment in (day, day + timedelta(hours=5), day + timedelta(days=1)):
        daily_backup(source, folder, moment)
    assert len(list(folder.iterdir())) == 2
