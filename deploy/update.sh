#!/usr/bin/env bash
# Di PC tujuan: ambil versi terbaru dari Docker Hub. Pakai: deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."
image=$(sed -n 's/^ATARASHI_IMAGE=//p' .env)
[[ $image == */* ]] || { echo "ATARASHI_IMAGE di .env belum menunjuk ke Docker Hub." >&2; exit 1; }

# Backup dibuat oleh versi yang sedang dipakai, sebelum database disentuh versi baru.
docker compose run --rm -T web backup
stale=$(docker image inspect -f '{{.Id}}' atarashi:previous 2>/dev/null || true)
docker tag "$image" atarashi:previous
docker compose pull web
docker compose up -d --wait web
# Hapus versi dua rilis lalu; ditolak Docker jika masih dipakai, dan itu tidak apa-apa.
if [[ -n $stale ]]; then docker rmi "$stale" >/dev/null 2>&1 || true; fi
echo "Selesai. Versi sebelumnya tersimpan sebagai atarashi:previous."
