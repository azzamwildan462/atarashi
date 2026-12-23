import sqlite3
from pathlib import Path

import pytest

from atarashi.auth import authenticate, hash_password
from atarashi.db import connect
from atarashi.store import list_categories, list_papers

FIX = Path(__file__).parent / "fixtures"
V1 = (FIX / "schema_v1.sql").read_text()
V2 = (FIX / "schema_v2.sql").read_text()
V3 = (FIX / "schema_v3.sql").read_text()
V4 = (FIX / "schema_v4.sql").read_text()


def test_single_user_database_becomes_superadmin_account(tmp_path):
    path = tmp_path / "a.db"
    old = sqlite3.connect(path)
    old.executescript(V1)
    old.execute("INSERT INTO settings VALUES ('password', ?)", (hash_password("rahasia-panjang"),))
    old.executescript("""
      INSERT INTO papers VALUES (7,'2612.00001','Judul','Abstrak','["A"]','2026-12-18T00:00:00Z',
        '2026-12-18T00:00:00Z','["cs.RO"]','https://arxiv.org/abs/2612.00001',NULL,'2026-12-18T00:00:00Z',1,1);
      INSERT INTO categories VALUES (3,'Motion','',50,1);
      INSERT INTO category_rules VALUES (1,3,'keyword','motion planning',3);
      INSERT INTO matches VALUES (7,3,100,'["motion planning"]');
      INSERT INTO sessions VALUES ('x','y','2030-01-01T00:00:00Z');
      PRAGMA user_version = 1;
    """)
    old.close()

    conn = connect(path)
    user = authenticate(conn, "admin", "rahasia-panjang")
    assert conn.execute("SELECT role FROM users WHERE id = ?", (user,)).fetchone()[0] == "superadmin"
    [category] = list_categories(conn, user_id=user)
    assert (category.id, category.keywords[0].text) == (3, "motion planning")
    [paper] = list_papers(conn, user, state="saved", q="judul")[0]
    assert (paper["read"], paper["matches"][0]["score"]) == (True, 100)
    assert conn.execute("SELECT count(*) FROM settings WHERE key = 'password'").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.execute("DELETE FROM users")
    assert conn.execute("SELECT count(*) FROM category_rules").fetchone()[0] == 0  # FK tetap aktif
    conn.close()
    connect(path).close()  # migrasi tidak dijalankan dua kali


@pytest.mark.parametrize("version,script", [(1, V1), (2, V2), (3, V3), (4, V4)])
def test_fresh_and_migrated_schema_are_the_same(tmp_path, version, script):
    old = sqlite3.connect(tmp_path / "old.db")
    old.executescript(f"{script}PRAGMA user_version = {version};")
    old.close()

    def shape(path):
        c = connect(path)
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]
        return {t: ([tuple(r)[1:] for r in c.execute(f"PRAGMA table_info({t})")],
                    sorted(tuple(r)[2:] for r in c.execute(f"PRAGMA foreign_key_list({t})")))
                for t in tables}

    assert shape(tmp_path / "old.db") == shape(tmp_path / "new.db")


def test_version_2_keeps_jobs_and_matches(tmp_path):
    path = tmp_path / "a.db"
    old = sqlite3.connect(path)
    old.executescript(V2 + """
      INSERT INTO users VALUES (1,'admin','!','superadmin',1,'2026-12-18T00:00:00Z');
      INSERT INTO categories VALUES (3,1,'Motion','',50,1);
      INSERT INTO papers VALUES (7,'2612.00001','Judul','Abstrak','["A"]','2026-12-18T00:00:00Z',
        '2026-12-18T00:00:00Z','["cs.RO"]','https://arxiv.org/abs/2612.00001',NULL,'2026-12-18T00:00:00Z');
      INSERT INTO matches VALUES (7,3,100,'[]');
      INSERT INTO jobs (id,kind,category_id,created_at) VALUES (5,'refresh_category',3,'2026-12-18T00:00:00Z');
      PRAGMA user_version = 2;""")
    old.close()
    conn = connect(path)
    assert list_categories(conn)[0].semantic is True
    assert list_papers(conn, 1)[0][0]["matches"][0]["similarity"] is None
    assert conn.execute("SELECT id, kind, category_id FROM jobs").fetchall()[0][:] == (5, "refresh_category", 3)


def test_version_4_papers_survive_rebuild(tmp_path):
    path = tmp_path / "a.db"
    old = sqlite3.connect(path)
    old.executescript(V4 + """
      INSERT INTO users VALUES (1,'admin','!','superadmin',1,'2026-12-18T00:00:00Z');
      INSERT INTO categories VALUES (3,1,'Motion','',50,1,1,NULL,0);
      INSERT INTO category_rules VALUES (1,3,'keyword','motion planning',3);
      INSERT INTO papers VALUES (7,'2612.00001','Judul unik','Abstrak','["A"]','2026-12-18T00:00:00Z',
        '2026-12-18T00:00:00Z','["cs.RO"]','https://arxiv.org/abs/2612.00001','10.1/ABC','2026-12-18T00:00:00Z',NULL);
      INSERT INTO matches VALUES (7,3,100,'[]',NULL);
      INSERT INTO paper_states VALUES (1,7,1,1);
      INSERT INTO embeddings VALUES (7,x'00');
      PRAGMA user_version = 4;""")
    old.close()
    conn = connect(path)
    [p] = list_papers(conn, 1, q="unik")[0]
    assert (p["read"], p["saved"], p["doi"], len(p["matches"])) == (True, True, "10.1/abc", 1)
    assert conn.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.execute("UPDATE papers SET title = 'Ganti'")
    assert list_papers(conn, 1, q="unik")[0] == [] and list_papers(conn, 1, q="ganti")[0]
    assert conn.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 0  # trigger ikut dibuat ulang
    conn.execute("DELETE FROM papers")
    assert conn.execute("SELECT count(*) FROM matches").fetchone()[0] == 0


def test_old_database_backed_up_before_migration(tmp_path):
    path = tmp_path / "atarashi.db"
    old = sqlite3.connect(path)
    old.executescript(V4 + "\nPRAGMA user_version = 4;")
    old.close()
    connect(path).close()
    [copy] = (tmp_path / "backup").glob("atarashi-*-sebelum-v5.db")
    assert sqlite3.connect(copy).execute("PRAGMA user_version").fetchone()[0] == 4
    connect(path).close()
    assert len(list((tmp_path / "backup").glob("*.db"))) == 1  # versi terbaru tidak dibackup lagi


def test_new_database_needs_no_backup(tmp_path):
    connect(tmp_path / "atarashi.db").close()
    assert not (tmp_path / "backup").exists()
