import sqlite3
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

SCHEMA_VERSION = 1


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA cache_size = -4000")
    _migrate(conn)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Transaksi tulis; jika sudah berada di dalam transaksi, ikut yang luar."""
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _migrate(conn: sqlite3.Connection) -> None:
    if _version(conn) == SCHEMA_VERSION:
        return
    # Web dan worker bisa mulai bersamaan, jadi versi dicek ulang setelah lock didapat.
    with transaction(conn):
        version = _version(conn)
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"Database versi {version} lebih baru daripada program ini")
        if version == 0:
            for statement in _statements(files("atarashi").joinpath("schema.sql").read_text()):
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _statements(sql: str):
    """Pecah skrip SQL; `executescript` tidak dipakai karena ia meng-commit transaksi."""
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            yield buffer
            buffer = ""
