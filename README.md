# Atarashi

Pemantau riset baru untuk PC kecil. Sumbernya arXiv dan OpenAlex; kategorinya memakai kata kunci, kemiripan makna,
kampus, dan penulis. Kabar dikirim lewat web dan Telegram, dan satu server bisa dipakai banyak akun.
Tiap akun punya kategori, paper tersimpan, dan status baca sendiri, serta bisa masuk dari banyak perangkat.
Rancangan lengkap ada di `docs/superpowers/specs/`.

## Pasang

PC tujuan butuh Docker, Compose v2, dan systemd. Salin `compose.yaml`, `.env.example`, dan folder
`deploy/` ke sana (atau `git clone` repo ini), lalu dari folder itu:

```bash
sudo deploy/install.sh namamu/atarashi
```

Skrip itu mengambil image dari Docker Hub, meminta username dan password superadmin, menyalakan web
di port 8080, dan memasang jadwal tiap jam. Akun lain dibuat superadmin lewat menu **Akun** di web.
Tidak ada pendaftaran terbuka.

Tanpa Docker Hub: jalankan `deploy/ship.sh pengguna@alamat-pc` dari laptop, lalu
`sudo deploy/install.sh` di PC tujuan.

Untuk memastikan model makna berjalan di prosesor PC itu: `docker compose run --rm worker check-model`.
Jika gagal, Atarashi tetap berjalan dengan kata kunci saja (mode hemat).

Model berjalan lokal; paper dan kategori tidak dikirim ke layanan AI. Telemetri bawaan `onnxruntime` dimatikan.

## Notifikasi Telegram

1. Buat bot lewat @BotFather (`/newbot`). Superadmin menempel tokennya di halaman **Akun**.
2. Tiap akun membuka **Pengaturan**, lalu **Hubungkan Telegram**.

Rangkuman dikirim sekali sehari (bawaan 07.00). Kategori tertentu bisa dibuat langsung, paling banyak 5 pesan per hari.
Token disimpan di `data/telegram-token` dan tidak ikut backup, jadi pasang lagi setelah pindah PC.

Database disalin otomatis sekali sehari ke `data/backup/`; tujuh salinan terakhir disimpan, termasuk salinan sebelum update.

## Kampus, penulis, dan jurnal

Data kampus dan penulis datang dari OpenAlex, biasanya 1-4 hari setelah terbit, dan tidak selalu lengkap.
Ini berjalan tanpa key. Jika jatah hariannya habis, superadmin bisa memasang key gratis di halaman **Akun**.

## Aplikasi dan API

Buka alamat web di HP, lalu pilih **Tambahkan ke layar utama**. Pemasangan penuh sebagai aplikasi butuh HTTPS,
misalnya lewat Tailscale; setelah itu isi `ATARASHI_HTTPS=1` di `.env`.

Untuk aplikasi buatan sendiri, buat token di **Pengaturan**, lalu kirim `Authorization: Bearer <token>` ke `/api/v1/...`.
Skema lengkapnya ada di `/api/v1/openapi.json`.

## Rilis ke Docker Hub

Workflow `.github/workflows/docker.yml` menjalankan tes, mencoba image, lalu mengunggahnya untuk
Intel/AMD dan ARM. Sekali saja, di GitHub: **Settings > Secrets and variables > Actions**

- Variable `DOCKERHUB_USERNAME`: username Docker Hub
- Secret `DOCKERHUB_TOKEN`: access token Docker Hub dengan izin Read & Write

| Pemicu | Tag yang diunggah |
|---|---|
| Push ke cabang utama | `latest`, `sha-xxxxxxx` |
| `git tag v0.2.0 && git push --tags` | `0.2.0`, `0.2`, `sha-xxxxxxx` |
| Pull request | tidak diunggah, hanya diuji |

Repo yang baru dibuat otomatis oleh unggahan pertama biasanya publik. Image tidak memuat password atau data.

## Update dan rollback

Update berjalan sendiri: push ke cabang utama → GitHub Actions menguji dan mengunggah `latest`
ke Docker Hub → Watchtower di PC tujuan mengeceknya tiap 5 menit, menarik image baru, lalu membuat
ulang container web. Worker ikut memakai versi baru pada jalan berikutnya. Watchtower ini memakai
scope `atarashi`, jadi tidak menyentuh container lain dan tidak bentrok dengan Watchtower lain di PC
yang sama. Ia hanya dipasang jika image dari Docker Hub.

Sebelum versi baru mengubah struktur database, salinannya dibuat di
`data/backup/atarashi-<waktu>-sebelum-v<versi>.db`.

Ingin update sekarang tanpa menunggu: `deploy/update.sh`. Jika memakai cara tanpa Docker Hub,
jalankan lagi `deploy/ship.sh`. Jika image di Docker Hub privat, Watchtower butuh login: tambahkan
`/root/.docker/config.json:/config.json:ro` ke `volumes` layanan `watchtower` setelah `sudo docker login`.

Versi satu password yang diperbarui ke versi ini berubah menjadi akun superadmin bernama `admin` dengan password lama.

Rollback ke versi tertentu, di PC tujuan. Tag `sha-xxxxxxx` ada di Docker Hub untuk tiap push.
Watchtower dihentikan dulu supaya tidak langsung menaikkan versinya lagi. Jika update mengubah
struktur database, versi lama menolak membukanya, jadi pulihkan juga backup `sebelum-v...`-nya.
Perubahan setelah backup itu akan hilang.

```bash
docker compose stop watchtower
sudo systemctl stop atarashi-worker.timer atarashi-worker.path atarashi-worker.service
docker compose stop web
sed -i 's|^ATARASHI_IMAGE=.*|ATARASHI_IMAGE=namamu/atarashi:sha-xxxxxxx|' .env
mkdir -p data/diganti && mv data/atarashi.db* data/diganti/   # lewati dua baris ini jika
cp data/backup/atarashi-<waktu>.db data/atarashi.db           # struktur database tidak berubah
docker compose up -d web
sudo systemctl start atarashi-worker.timer atarashi-worker.path
```

Untuk kembali mengikuti rilis baru, isi lagi `ATARASHI_IMAGE=namamu/atarashi:latest` lalu
`docker compose up -d web watchtower`.

Jika file `deploy/atarashi-worker.*` atau `compose.yaml` berubah, jalankan lagi `sudo deploy/install.sh`.

## Perintah berguna di PC tujuan

```bash
docker compose run --rm web set-password <username>  # lupa password
docker compose run --rm web backup           # backup sekarang
systemctl list-timers atarashi-worker.timer  # jadwal berikutnya
journalctl -u atarashi-worker -n 50          # log pengambilan paper
```

## Akses dari luar rumah

Jangan membuka port router. Pakai Tailscale. Jika memakai HTTPS lewat `tailscale serve`,
isi `ATARASHI_BIND=127.0.0.1` dan `ATARASHI_HTTPS=1` di `.env`, lalu `docker compose up -d web`.
Tanpa HTTPS, password melintas tanpa enkripsi di jaringan rumah.

## Pengembangan

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e '.[dev]'
PYTHONPATH= .venv/bin/pytest -n auto
uv pip compile --python-version 3.12 --generate-hashes pyproject.toml -o requirements.lock
```

`PYTHONPATH=` diperlukan jika ROS aktif di shell.
