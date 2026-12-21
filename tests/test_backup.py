import sqlite3

from atarashi.db import backup
from atarashi.store import list_papers, upsert_paper


def test_backup_is_complete_and_keeps_seven(conn, paper, data_dir):
    upsert_paper(conn, paper)
    for i in range(9):
        last = backup(data_dir / "atarashi.db", data_dir / "backup", f"2026-12-{i + 1:02d}")
    files = sorted(p.name for p in (data_dir / "backup").iterdir())
    assert len(files) == 7 and files[0] == "atarashi-2026-12-03.db"
    copy = sqlite3.connect(last)
    assert copy.execute("SELECT count(*) FROM papers").fetchone()[0] == len(list_papers(conn)[0])
    copy.close()
