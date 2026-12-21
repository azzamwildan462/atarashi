#!/usr/bin/env bash
# Dari laptop: deploy/ship.sh pengguna@host [folder-tujuan]
set -euo pipefail
host=${1:?Pakai: deploy/ship.sh pengguna@host [folder-tujuan]}
target=${2:-atarashi}
[[ $target =~ ^[A-Za-z0-9/._-]+$ ]] || { echo "Folder tujuan tidak valid" >&2; exit 1; }
cd "$(dirname "$0")/.."

PYTHONPATH= .venv/bin/pytest -q -n auto

case $(ssh "$host" uname -m) in
  x86_64) arch=amd64 ;;
  aarch64) arch=arm64 ;;
  *) echo "Arsitektur PC tujuan tidak didukung" >&2; exit 1 ;;
esac
if docker buildx version >/dev/null 2>&1; then
  docker buildx build --platform "linux/$arch" --load -t atarashi:latest .
elif [[ $(docker info --format '{{.Architecture}}') == "$(ssh "$host" uname -m)" ]]; then
  docker build -t atarashi:latest .
else
  echo "Arsitektur berbeda; pasang docker buildx dulu." >&2; exit 1
fi

ssh "$host" "mkdir -p '$target/deploy' && { docker tag atarashi:latest atarashi:previous 2>/dev/null || true; }"
docker save atarashi:latest | gzip -1 | ssh "$host" 'gunzip | docker load'
scp -q compose.yaml .env.example "$host:$target/"
scp -q deploy/install.sh deploy/atarashi-worker.* "$host:$target/deploy/"
if ssh "$host" "test -f '$target/data/atarashi.db'"; then
  ssh "$host" "cd '$target' && docker compose run --rm -T web backup && docker compose up -d web"
else
  echo "Pemasangan pertama. Di PC tujuan jalankan: cd $target && sudo deploy/install.sh"
fi
