#!/usr/bin/env bash
# Pasang di PC tujuan.
#   Dari Docker Hub:        sudo deploy/install.sh namamu/atarashi
#   Image kiriman ship.sh:  sudo deploy/install.sh
set -euo pipefail
[[ $EUID -eq 0 && -n ${SUDO_UID:-} ]] || { echo "Jalankan dengan sudo dari pengguna biasa." >&2; exit 1; }
dir=$(cd "$(dirname "$0")/.." && pwd)
[[ $dir =~ ^[A-Za-z0-9/._-]+$ ]] || { echo "Path folder tidak boleh memuat spasi atau simbol: $dir" >&2; exit 1; }
cd "$dir"
if [[ ! -f .env ]]; then
  sed "s/^PUID=.*/PUID=$SUDO_UID/; s/^PGID=.*/PGID=$SUDO_GID/" .env.example > .env
  chown "$SUDO_UID:$SUDO_GID" .env
fi
if [[ -n ${1:-} ]]; then
  [[ $1 =~ ^[a-z0-9._/-]+(:[A-Za-z0-9._-]+)?$ ]] || { echo "Nama image tidak valid: $1" >&2; exit 1; }
  image=$1; [[ $image == *:* ]] || image+=:latest
  sed -i '/^ATARASHI_IMAGE=/d' .env
  echo "ATARASHI_IMAGE=$image" >> .env
  docker compose pull web
fi
image=$(sed -n 's/^ATARASHI_IMAGE=//p' .env)
docker image inspect "${image:-atarashi:latest}" >/dev/null 2>&1 || {
  echo "Image belum ada. Sebutkan image Docker Hub, atau jalankan deploy/ship.sh dari laptop." >&2; exit 1; }
install -d -m 700 -o "$SUDO_UID" -g "$SUDO_GID" data

for unit in service timer path; do
  sed "s|@DIR@|$dir|g" "deploy/atarashi-worker.$unit" > "/etc/systemd/system/atarashi-worker.$unit"
done
systemctl daemon-reload

if ! docker compose run --rm -T web has-superadmin </dev/null; then
  docker compose run --rm web create-superadmin
fi
if [[ ${image:-} == */* ]]; then
  docker compose up -d web watchtower   # update otomatis dari Docker Hub
else
  docker compose up -d web
fi
systemctl enable --now atarashi-worker.timer atarashi-worker.path
echo "Selesai. Buka http://<alamat PC ini>:$(sed -n 's/^ATARASHI_PORT=//p' .env)"
