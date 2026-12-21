#!/usr/bin/env bash
# Pasang di PC tujuan: sudo deploy/install.sh
set -euo pipefail
[[ $EUID -eq 0 && -n ${SUDO_UID:-} ]] || { echo "Jalankan dengan sudo dari pengguna biasa." >&2; exit 1; }
dir=$(cd "$(dirname "$0")/.." && pwd)
[[ $dir =~ ^[A-Za-z0-9/._-]+$ ]] || { echo "Path folder tidak boleh memuat spasi atau simbol: $dir" >&2; exit 1; }
cd "$dir"
docker image inspect atarashi:latest >/dev/null || { echo "Image belum ada. Jalankan deploy/ship.sh dari laptop." >&2; exit 1; }

if [[ ! -f .env ]]; then
  sed "s/^PUID=.*/PUID=$SUDO_UID/; s/^PGID=.*/PGID=$SUDO_GID/" .env.example > .env
  chown "$SUDO_UID:$SUDO_GID" .env
fi
install -d -m 700 -o "$SUDO_UID" -g "$SUDO_GID" data

for unit in service timer path; do
  sed "s|@DIR@|$dir|g" "deploy/atarashi-worker.$unit" > "/etc/systemd/system/atarashi-worker.$unit"
done
systemctl daemon-reload

if ! docker compose run --rm -T web has-superadmin </dev/null; then
  docker compose run --rm web create-superadmin
fi
docker compose up -d web
systemctl enable --now atarashi-worker.timer atarashi-worker.path
echo "Selesai. Buka http://<alamat PC ini>:$(sed -n 's/^ATARASHI_PORT=//p' .env)"
