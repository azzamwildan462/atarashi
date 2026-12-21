# Atarashi Fase 0-1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pemantau arXiv berbasis kategori kata kunci dengan web UI, berjalan di Docker pada PC 2 core/1 GB, ditambah hasil ukur kelayakan model embedding.

**Architecture:** Satu image Docker dengan dua service: `web` yang selalu hidup dan `worker` sekali jalan. Keduanya berbagi SQLite WAL di `/data`. systemd host menyalakan worker tiap jam, atau ketika web membuat file `/data/trigger`.

**Tech Stack:** Python 3.12, FastAPI, Uvicorn, Jinja2, HTMX lokal, httpx, defusedxml, SQLite, pytest, Docker Compose, systemd.

**Spec:** `docs/superpowers/specs/2026-12-21-atarashi-design.md`

**Cakupan:** Fase 0 dan 1. Embedding dan tombol "Uji" (Fase 2), filter institusi/penulis (Fase 3), Telegram dan backup (Fase 4), serta token API (Fase 5) mendapat plan sendiri. UI tidak menampilkan isian yang belum berfungsi.

## Global Constraints

- `mem_limit`: web 150 MB, worker 400 MB. Target web 100 MB.
- Uvicorn satu proses. Web tidak pernah memuat model dan tidak mendapat akses Docker socket.
- arXiv: satu koneksi, jeda minimal 3 detik antarpermintaan, User-Agent `atarashi/0.1` tanpa data pribadi.
- Semua waktu disimpan sebagai UTC ISO-8601 berakhiran `Z`.
- Teks UI berbahasa Indonesia. Kata kunci berbahasa Inggris.
- Tes tidak memakai internet.
- Container berjalan sebagai non-root, dengan UID/GID dari `.env`.
- Image di-build di laptop, bukan di PC tujuan.

## Review Focus

1. arXiv membalas HTTP 200 berisi feed kosong padahal `totalResults` > 0: dianggap gagal, titik terakhir tidak maju (Task 4).
2. Paper baru diumumkan beberapa hari setelah tanggal submit: tetap tertangkap lewat jendela tumpang tindih 5 hari (Task 5).
3. "Cek sekarang" ditekan saat worker sedang jalan: permintaan tidak hilang (Task 5 dan 8).
4. Judul berisi HTML atau LaTeX seperti `<script>` dan `$x<y$`: tampil sebagai teks biasa (Task 7).
5. Kata kunci berupa bagian kata, misalnya `RL` di dalam "world": tidak dianggap cocok (Task 3).

## Struktur File

```
pyproject.toml
src/atarashi/
  config.py          lokasi data dan pengaturan dari environment
  db.py, schema.sql  koneksi dan migrasi
  models.py          dataclass bersama
  store.py           baca/tulis paper, kategori, match, job, run
  matching.py        aturan kecocokan dan skor (fungsi murni)
  arxiv.py           klien dan parser arXiv
  worker.py          alur sekali jalan
  auth.py            password, sesi, CSRF
  cli.py             `atarashi worker|web|set-password`
  web/app.py, web/api.py, web/pages.py, web/templates/, web/static/
tests/               satu file per modul, plus tests/fixtures/
bench/               Dockerfile, measure.py, abstracts.json
Dockerfile, compose.yaml, .env.example, .dockerignore
deploy/              unit systemd, install.sh, ship.sh
```

---

### Task 1: Ukur kelayakan di PC tujuan (Fase 0)

**Butuh dari pemilik proyek:** alamat SSH PC tujuan. Task 2-7 boleh dikerjakan lebih dulu jika akses belum ada.

**Files:** Create `.gitignore`, `bench/Dockerfile`, `bench/measure.py`, `bench/abstracts.json`, `docs/bench-result.md`

**Produces:** keputusan `embedding: ya/tidak` beserta nama model, dipakai plan Fase 2.

- [ ] **Step 1:** `git init` di akar proyek. `.gitignore` memuat `data/`, `secrets/`, `.env`, `.venv/`, `__pycache__/`. Commit dokumen yang sudah ada.
- [ ] **Step 2:** Di PC tujuan jalankan `uname -m; nproc; free -m; docker version; docker compose version; systemctl show docker containerd -p MemoryCurrent`. Catat hasilnya. Berhenti dan lapor jika arsitekturnya bukan `x86_64` atau `aarch64`.
- [ ] **Step 3:** Isi `abstracts.json` dengan 200 judul + abstrak cs.RO dari arXiv.
- [ ] **Step 4:** Tulis `measure.py <model_dir>`: ONNX Runtime dengan 1 thread, batch 8, maksimal 256 token. Cetak JSON `{model, load_s, embed_s, peak_rss_mb}`; puncak RAM dari `resource.getrusage(RUSAGE_SELF).ru_maxrss`.
- [ ] **Step 5:** Build di laptop dengan `docker buildx build --platform <arch tujuan> --load`. Image berisi MiniLM int8 dan BGE-small int8. Kirim lewat `docker save | ssh <host> docker load`.
- [ ] **Step 6:** Jalankan tiap model tiga kali dengan `docker run --rm --memory 400m --memory-swap 400m`.
- [ ] **Step 7:** Tulis `docs/bench-result.md`. Lolos jika `peak_rss_mb < 300` dan `load_s + embed_s < 300`. Commit.

### Task 2: Paket, database, dan penyimpanan

**Files:** Create `pyproject.toml`, `config.py`, `models.py`, `db.py`, `schema.sql`, `store.py`; Test `tests/test_store.py`, `tests/conftest.py`

**Produces:**
```python
@dataclass(frozen=True)
class Paper:
    arxiv_id: str            # tanpa versi, mis. "2612.01234"
    title: str; abstract: str; authors: tuple[str, ...]
    published: str; updated: str
    categories: tuple[str, ...]; url: str; doi: str | None

@dataclass(frozen=True)
class Keyword:
    text: str; weight: int   # 1..5

@dataclass(frozen=True)
class Category:
    id: int | None; name: str; description: str
    keywords: tuple[Keyword, ...]; excluded: tuple[str, ...]
    arxiv_fields: tuple[str, ...]; threshold: int = 50; active: bool = True

@dataclass(frozen=True)
class MatchResult:
    score: int; matched: tuple[str, ...]

# db.py
def connect(path: Path) -> sqlite3.Connection   # WAL, foreign_keys, busy_timeout 5000, migrasi
# store.py; semua menerima conn sebagai argumen pertama
def upsert_paper(conn, p: Paper) -> tuple[int, bool]            # (id, berubah_atau_baru)
def save_category(conn, c: Category) -> int                     # ValueError jika tidak valid
def get_category(conn, id: int) -> Category | None
def list_categories(conn, active_only: bool = False) -> list[Category]
def delete_category(conn, id: int) -> None
def set_match(conn, paper_id: int, category_id: int, m: MatchResult | None) -> None  # None menghapus
def list_papers(conn, category_id=None, state="all", q="", cursor=None, limit=30) -> tuple[list[dict], str | None]
def set_state(conn, paper_id: int, *, read: bool | None = None, saved: bool | None = None) -> None
def enqueue(conn, kind: str, category_id: int | None = None) -> int   # "run_now" | "refresh_category"
def next_job(conn) -> dict | None                               # menandai "running"
def finish_job(conn, id: int, error: str | None = None) -> None
def purge_unmatched(conn, days: int = 90) -> int
```
Tabel: `papers`, `papers_fts`, `categories`, `category_rules`, `matches`, `jobs`, `source_state`, `runs`, `settings`, `sessions`. Migrasi memakai `PRAGMA user_version`. Kursor halaman = `published` + `id`. `state` = `all|unread|saved`.

- [ ] **Step 1: Tulis tes gagal**
```python
def test_upsert_same_paper_once(conn, paper):
    pid, changed = upsert_paper(conn, paper)
    assert changed
    assert upsert_paper(conn, paper) == (pid, False)
    assert upsert_paper(conn, replace(paper, title="Baru")) == (pid, True)

def test_upsert_keeps_user_state(conn, paper):
    pid, _ = upsert_paper(conn, paper)
    set_state(conn, pid, saved=True)
    upsert_paper(conn, replace(paper, title="Baru"))
    assert list_papers(conn, state="saved")[0][0]["id"] == pid

@pytest.mark.parametrize("bad", [
    dict(name=" "), dict(keywords=(), arxiv_fields=()),
    dict(keywords=(Keyword("x", 6),)), dict(threshold=101)])
def test_invalid_category_rejected(conn, category, bad):
    with pytest.raises(ValueError):
        save_category(conn, replace(category, **bad))

def test_paging_has_no_gap_or_repeat(conn, make_papers):
    make_papers(65, same_published=True)
    seen, cur = [], None
    while True:
        rows, cur = list_papers(conn, cursor=cur)
        seen += [r["id"] for r in rows]
        if cur is None: break
    assert len(seen) == len(set(seen)) == 65

def test_search_accepts_fts_syntax_as_text(conn, paper):
    upsert_paper(conn, paper)
    list_papers(conn, q='"unclosed AND (')   # tidak boleh error

def test_purge_keeps_matched_and_saved(conn, old_papers):
    # old_papers: tiga paper berumur 91 hari: cocok, disimpan, dan tidak keduanya
    assert purge_unmatched(conn) == 1
```
- [ ] **Step 2:** `pytest tests/test_store.py -v`, hasil: FAIL karena modul belum ada.
- [ ] **Step 3:** Implementasikan. Job yang tertinggal `running` lebih dari 30 menit dikembalikan ke `queued` oleh `next_job`. Job identik yang masih `queued` tidak digandakan.
- [ ] **Step 4:** Tes lulus. Commit `feat: storage layer`.

### Task 3: Pencocokan kata kunci

**Files:** Create `matching.py`; Test `tests/test_matching.py`

**Consumes:** `Paper`, `Category`, `Keyword`, `MatchResult` dari Task 2.
**Produces:** `def match(paper: Paper, category: Category) -> MatchResult | None`

Aturan: normalisasi NFKC + casefold, karakter non-alfanumerik menjadi spasi, frasa cocok pada batas kata, dan `s` opsional di akhir frasa. Kata kunci di judul bernilai bobot x2, di abstrak saja x1, tidak dijumlahkan. `k = min(1, total/6)`, `score = round(100*k)`. Bidang arXiv cocok jika salah satu kategori paper termasuk. Tanpa kata kunci, paper yang lolos bidang mendapat skor 100.

- [ ] **Step 1: Tulis tes gagal**
```python
@pytest.mark.parametrize("title,abstract,score", [
    ("Motion Planning for Arms", "", 100),
    ("Arms", "We study motion-planning.", 50),
    ("Robot motion plannings", "", 100),
    ("Arms", "Nothing here", None)])
def test_score(title, abstract, score): ...   # keyword ("motion planning", 3), ambang 50

def test_partial_word_not_matched():          # keyword "RL", judul "World models" -> None
def test_excluded_wins():                     # keyword di judul, excluded di abstrak -> None
def test_field_is_and_with_keywords():        # keyword cocok, bidang cs.CV, kategori cs.RO -> None
def test_cross_listed_field_matches():        # categories ("cs.AI","cs.RO"), bidang cs.RO -> cocok
def test_matched_reasons():                   # .matched == ("motion planning",)
```
Isi badan tes mengikuti komentar di barisnya, masing-masing satu assertion pada hasil `match`.
- [ ] **Step 2:** Jalankan, hasil: FAIL. Implementasikan. Jalankan, hasil: PASS. Commit `feat: keyword matching`.

### Task 4: Klien arXiv

**Files:** Create `arxiv.py`; Test `tests/test_arxiv.py`, `tests/fixtures/arxiv_{page,empty_bug,error}.xml`

**Produces:**
```python
class SourceError(Exception): ...
def parse_feed(xml: bytes) -> tuple[int, list[Paper]]           # (totalResults, papers)
def build_queries(categories: list[Category]) -> list[str]      # unik, terurut
class ArxivClient:
    def __init__(self, http: httpx.Client, sleep=time.sleep, clock=time.monotonic): ...
    def fetch(self, query: str, since: datetime, until: datetime) -> Iterator[list[Paper]]
```
Endpoint `https://export.arxiv.org/api/query`, 100 paper per halaman, terurut `submittedDate` menurun, dan rentang `submittedDate:[YYYYMMDDHHMM TO YYYYMMDDHHMM]` UTC. Kategori yang punya bidang menghasilkan `cat:X` per bidang. Kategori tanpa bidang menghasilkan gabungan `ti:"kw" OR abs:"kw"`.

- [ ] **Step 1:** Simpan satu halaman respons asli sebagai `arxiv_page.xml`. Buat dua fixture lain dari salinannya: tanpa entry dengan `totalResults` 250, dan satu entry berjudul `Error`.
- [ ] **Step 2: Tulis tes gagal**
```python
def test_parse_strips_version_and_whitespace():
    _, papers = parse_feed(PAGE)
    assert all(re.fullmatch(r"\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7}", p.arxiv_id) for p in papers)
    assert all("\n" not in p.title and "  " not in p.title for p in papers)

@pytest.mark.parametrize("body", [EMPTY_BUG, ERROR, b"<html>", b""])
def test_bad_feed_raises(body):
    with pytest.raises(SourceError):
        parse_feed(body)

def test_shared_field_queried_once():
    assert build_queries([ro_cat_1, ro_cat_2]) == ["cat:cs.RO"]

def test_requests_spaced_three_seconds(fake_http, fake_clock): ...  # 3 halaman -> 2 sleep, masing-masing >= 3
def test_retry_after_honoured(fake_http, fake_clock): ...           # 429 dgn Retry-After: 20 -> sleep 20, lalu berhasil
def test_gives_up_after_three_attempts(fake_http): ...              # 503 terus -> SourceError
```
- [ ] **Step 3:** Jalankan, hasil: FAIL. Implementasikan dengan `defusedxml`, timeout 30 detik, dan maksimal 3 percobaan. Jalankan, hasil: PASS. Commit `feat: arxiv client`.

### Task 5: Worker

**Files:** Create `worker.py`, `cli.py`; Test `tests/test_worker.py`

**Consumes:** `store`, `match`, `ArxivClient`, `build_queries`.
**Produces:** `def run_once(conn, client, now: datetime, lock_path: Path) -> int` dengan kode keluar 0 (sukses, atau worker lain sedang jalan) dan 1 (ada sumber gagal); perintah `atarashi worker`.

Alur: ambil `flock`, cek jadwal, kerjakan semua job sampai antrean kosong, purge, lalu keluar. Pengambilan berkala jatuh tempo jika sukses terakhir minimal 55 menit lalu; `run_now` mengabaikan batas itu. Titik terakhir disimpan per kueri. `since = max(titik - 5 hari, now - 30 hari)`; kueri baru mulai dari 30 hari. `refresh_category` mengambil 30 hari untuk kategori itu dan mencocokkan ulang semua paper lokal.

- [ ] **Step 1: Tulis tes gagal** (klien palsu, SQLite sementara)
```python
def test_new_paper_lands_in_category(): ...        # satu paper cocok -> satu match
def test_watermark_unchanged_when_page_two_fails(): ...  # halaman 1 tersimpan, titik tetap, kode 1
def test_other_query_continues_after_failure(): ...      # kueri 1 gagal, paper kueri 2 tersimpan
def test_late_announced_paper_found(): ...         # published 4 hari sebelum titik -> tersimpan
def test_long_downtime_capped_at_30_days(): ...    # titik 60 hari lalu -> since == now - 30 hari
def test_job_added_during_run_is_processed(): ...  # klien palsu memanggil enqueue saat fetch -> job "done"
def test_second_worker_exits_zero(): ...           # lock dipegang -> 0, tanpa fetch
def test_edited_keywords_drop_old_match(): ...     # ubah kata kunci + refresh -> match lama hilang
```
- [ ] **Step 2:** Jalankan, hasil: FAIL. Implementasikan dengan commit per halaman. Jalankan, hasil: PASS. Commit `feat: worker`.

### Task 6: Login dan API

**Files:** Create `auth.py`, `web/app.py`, `web/api.py`; Modify `cli.py`; Test `tests/test_auth.py`, `tests/test_api.py`

**Produces:** `create_app(config: Config) -> FastAPI`; `current_session(request) -> Session` (berisi `csrf: str`); perintah `atarashi web` dan `atarashi set-password`.

Password memakai `hashlib.scrypt` (n=2^14, r=8, p=1) dan minimal 10 karakter. Sesi berlaku 30 hari; hanya hash tokennya yang disimpan. Cookie `HttpOnly`, `SameSite=Lax`, dan `Secure` jika `ATARASHI_HTTPS=1`. Sepuluh kali gagal login dalam 15 menit menghasilkan 429. Semua permintaan yang mengubah data wajib membawa `X-CSRF-Token` atau isian form `csrf`.

Endpoint: `categories` (GET, POST, dan GET/PATCH/DELETE per ID), `papers` (GET, dan GET per ID), `papers/{id}/state` (PATCH), `status` (GET), `runs` (POST), `jobs/{id}` (GET), semuanya di bawah `/api/v1`. Selain itu ada `/healthz` tanpa login. Menyimpan kategori dan `POST /runs` memanggil `enqueue`, lalu membuat `/data/trigger`.

- [ ] **Step 1: Tulis tes gagal**
```python
def test_every_api_route_requires_login(app, anon):
    for r in app.routes:
        if r.path.startswith("/api/"):
            for m in r.methods - {"HEAD", "OPTIONS"}:
                assert anon.request(m, re.sub(r"{\w+}", "1", r.path)).status_code == 401

def test_write_without_csrf_is_403(client): ...
def test_eleventh_login_attempt_is_429(anon): ...
def test_changing_password_ends_sessions(client): ...      # berikutnya 401
def test_create_category_enqueues_and_triggers(client, data_dir):
    r = client.post("/api/v1/categories", json=VALID)
    assert r.status_code == 201 and (data_dir / "trigger").exists()
def test_invalid_category_is_422_with_field(client): ...   # respons menyebut "keywords"
def test_status_reports_last_success_and_error(client): ...
```
- [ ] **Step 2:** Jalankan, hasil: FAIL. Implementasikan. Jalankan, hasil: PASS. Commit `feat: auth and json api`.

### Task 7: Halaman web

**Files:** Create `web/pages.py`, `web/templates/{base,login,home,_papers,category_form,settings}.html`, `web/static/{style.css,htmx.min.js}`; Test `tests/test_pages.py`

**Consumes:** `store`, `current_session`, dan helper enqueue + trigger dari Task 6.
**Produces:** `/login`, `/`, `/c/{id}`, `/categories/new`, `/categories/{id}/edit`, `/settings`.

Tata letak mengikuti sketsa di bagian 7 spec, tanpa isian fase berikutnya. Kartu paper memuat judul, penulis (3 pertama + "dkk."), tanggal, 300 karakter abstrak, skor, kata yang cocok, serta tombol Buka, Simpan, dan Tandai dibaca. Beranda kosong menampilkan "Belum ada kategori" dan tombol membuatnya. Pengaturan memuat status sumber, 50 proses terakhir, "Cek sekarang", dan ganti password. Waktu tampil sesuai `ATARASHI_TZ`, bawaan `Asia/Jakarta`.

- [ ] **Step 1: Tulis tes gagal**
```python
def test_title_is_escaped(client, add_paper):
    add_paper(title="<script>alert(1)</script> $x<y$")
    html = client.get("/").text
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html

def test_only_http_links_rendered(client, add_paper): ...  # url "javascript:..." -> tanpa href
def test_form_keeps_input_on_error(client): ...            # nama tetap terisi, pesan error tampil
def test_unread_counts_per_category(client): ...
def test_stale_source_warning(client): ...                 # sukses terakhir > 24 jam -> "Sumber bermasalah"
def test_no_external_assets(client): ...                   # tidak ada src/href stylesheet ke http(s)
```
- [ ] **Step 2:** Jalankan, hasil: FAIL. Implementasikan. Jalankan, hasil: PASS.
- [ ] **Step 3:** Jalankan lokal dan periksa tangkapan layar pada lebar 390 px dan 1280 px: tidak ada gulir horizontal dan semua tombol berfungsi. Commit `feat: web ui`.

### Task 8: Docker dan jadwal

**Files:** Create `Dockerfile`, `compose.yaml`, `.env.example`, `.dockerignore`, `deploy/atarashi-worker.{service,timer,path}`, `deploy/install.sh`, `deploy/ship.sh`, `README.md`

- [ ] **Step 1:** Dockerfile multi-stage `python:3.12-slim`; entrypoint `atarashi`. Pada fase ini image belum berisi model.
- [ ] **Step 2:** Compose: kedua service memakai image yang sama, `user: "${PUID}:${PGID}"`, `./data:/data`, `read_only: true`, tmpfs `/tmp`, log `max-size: 5m` dan `max-file: 3`. `web`: `restart: unless-stopped`, port `${ATARASHI_BIND:-0.0.0.0}:8080:8080`, healthcheck `/healthz`, `mem_limit: 150m`. `worker`: `profiles: [worker]`, `mem_limit: 400m`, `cpu_shares: 256`.
- [ ] **Step 3:** Unit systemd:
  - `.service`: `Type=oneshot`, `ExecStartPre=/bin/rm -f <dir>/data/trigger`, `ExecStart=docker compose run --rm worker`, `TimeoutStartSec=30min`.
  - `.timer`: `OnCalendar=hourly`, `Persistent=true`, `RandomizedDelaySec=300`.
  - `.path`: `PathExists=<dir>/data/trigger`. Dipilih karena diperiksa ulang setelah service selesai, jadi permintaan saat worker berjalan tidak hilang.
- [ ] **Step 4:** `install.sh` mengisi `<dir>`, membuat `data/` dengan pemilik yang benar, dan mengaktifkan timer + path. `ship.sh <host>` menjalankan tes, build sesuai arsitektur host, memberi tag image lama `previous`, mengirim image baru, lalu `docker compose up -d`. README memuat pemasangan, update, dan rollback.
- [ ] **Step 5:** Verifikasi di laptop: `docker compose up -d web`, set password, buat kategori, lalu `docker compose run --rm worker`. Hasil: paper asli tampil di web dan file di `data/` bukan milik root. Commit `feat: docker deployment`.

### Task 9: Pasang dan uji di PC tujuan

- [ ] **Step 1:** Minta persetujuan pemilik proyek, lalu jalankan `ship.sh` dan `install.sh`.
- [ ] **Step 2:** Buat kategori Motion Planning dari HP: bidang `cs.RO`; kata kunci motion planning 3, trajectory optimization 2, motion optimization 3, robot planning 3; ambang 50. Hasil: paper 30 hari terakhir muncul tanpa menunggu jadwal.
- [ ] **Step 3:** Tekan "Cek sekarang" saat worker berjalan. Hasil: job kedua berstatus `done`.
- [ ] **Step 4:** Catat `docker stats --no-stream` untuk web dan RAM puncak worker. Hasil: di bawah 150 MB dan 400 MB, tanpa OOM di `journalctl -k`.
- [ ] **Step 5:** Dengan izin pemilik proyek, reboot PC. Hasil: web kembali hidup dan timer aktif.
- [ ] **Step 6:** Tambahkan hasil ukur ke `docs/bench-result.md`. Commit. Lanjut menulis plan Fase 2.
