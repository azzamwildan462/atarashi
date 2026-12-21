# Atarashi

Pemantau riset baru untuk PC kecil. Saat ini: arXiv, kategori berbasis kata kunci, dan web UI.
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

Skrip itu meminta password web, menyalakan web di port 8080, dan memasang jadwal tiap jam.

## Update dan rollback

Update: jalankan lagi `deploy/ship.sh`. Database disalin ke `data/backup/` sebelum web diganti.

Rollback, di PC tujuan:

```bash
docker tag atarashi:previous atarashi:latest && docker compose up -d web
```

## Perintah berguna di PC tujuan

```bash
docker compose run --rm web set-password     # lupa password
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
