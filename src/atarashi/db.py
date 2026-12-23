import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

SCHEMA_VERSION = 5


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA cache_size = -4000")
    # Migrasi membangun ulang tabel, jadi foreign key baru diaktifkan sesudahnya.
    conn.execute("PRAGMA foreign_keys = OFF")
    _migrate(conn, path)
    conn.execute("PRAGMA foreign_keys = ON")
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


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    if _version(conn) == SCHEMA_VERSION:
        return
    # Web dan worker bisa mulai bersamaan, jadi versi dicek ulang setelah lock didapat.
    with transaction(conn):
        version = _version(conn)
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"Database versi {version} lebih baru daripada program ini")
        scripts = ["schema.sql"]
        if version > 0:
            # Update otomatis (Watchtower) tidak menunggu siapa pun, jadi salinan dibuat di sini.
            label = f"{datetime.now(UTC):%Y%m%d-%H%M%S}-sebelum-v{SCHEMA_VERSION}"
            backup(path, path.parent / "backup", label)
            scripts = [f"migrate_{v}.sql" for v in range(version + 1, SCHEMA_VERSION + 1)]
        for script in scripts:
            for statement in _statements(files("atarashi").joinpath(script).read_text()):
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


def backup(source: Path, folder: Path, label: str, keep: int = 7) -> Path:
    """Salin database yang sedang dipakai secara utuh; hanya `keep` salinan terbaru disimpan."""
    folder.mkdir(exist_ok=True)
    target = folder / f"atarashi-{label}.db"
    partial = target.with_suffix(".tmp")
    partial.unlink(missing_ok=True)
    # Tanpa connect(): backup sebelum update tidak boleh memigrasi database.
    original, copy = sqlite3.connect(source), sqlite3.connect(partial)
    try:
        original.backup(copy)
    finally:
        copy.close()
        original.close()
    partial.replace(target)
    for old in sorted(folder.glob("atarashi-*.db"))[:-keep]:
        old.unlink()
    return target


def daily_backup(source: Path, folder: Path, now: datetime) -> None:
    """Satu salinan per hari; backup manual pada hari yang sama sudah cukup."""
    day = f"{now:%Y%m%d}"
    if not any(folder.glob(f"atarashi-{day}*.db")):
        backup(source, folder, day)
