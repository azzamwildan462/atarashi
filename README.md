# Atarashi

Pemantau riset baru untuk PC kecil. Saat ini: arXiv, kategori berbasis kata kunci, web UI, dan banyak akun.
Tiap akun punya kategori, paper tersimpan, dan status baca sendiri, serta bisa masuk dari banyak perangkat.
Rancangan lengkap ada di `docs/superpowers/specs/`.

## Pasang

PC tujuan butuh Docker, Compose v2, dan systemd. Dari laptop:

```bash
deploy/ship.sh pengguna@alamat-pc     # tes, build, dan kirim image
```

Lalu di PC tujuan (hanya pertama kali):

```bash
cd atarashi && sudo deploy/install.sh
```

Skrip itu meminta username dan password superadmin, menyalakan web di port 8080, dan memasang jadwal tiap jam.
Akun lain dibuat superadmin lewat menu **Akun** di web. Tidak ada pendaftaran terbuka.

## Update dan rollback

Update: jalankan lagi `deploy/ship.sh`. Database disalin ke `data/backup/` sebelum web diganti.

Versi satu password yang diperbarui ke versi ini berubah menjadi akun superadmin bernama `admin` dengan password lama.

Rollback, di PC tujuan. Jika update mengubah struktur database, versi lama menolak membukanya,
jadi pulihkan juga backup-nya. Perubahan setelah backup itu akan hilang.

```bash
sudo systemctl stop atarashi-worker.timer atarashi-worker.path atarashi-worker.service
docker compose stop web
docker tag atarashi:previous atarashi:latest
mkdir -p data/diganti && mv data/atarashi.db* data/diganti/   # lewati dua baris ini jika
cp data/backup/atarashi-<waktu>.db data/atarashi.db           # struktur database tidak berubah
docker compose up -d web
sudo systemctl start atarashi-worker.timer atarashi-worker.path
```

Jika file `deploy/atarashi-worker.*` berubah, jalankan lagi `sudo deploy/install.sh` setelah update.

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
