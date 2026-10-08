#!/usr/bin/env bash
#
# JobRadar — deploy blue-green tanpa downtime.
#
# Cara kerja (idempoten, aman dijalankan berulang):
#   1. Tentukan warna target (kebalikan warna aktif, atau --color).
#   2. Tarik image target dari GHCR (tag = commit SHA).
#   3. Jalankan container warna target (api + web) di samping warna lama.
#   4. Tunggu sampai keduanya benar-benar sehat (healthcheck lolos).
#   5. Arahkan Caddy ke warna target lalu `caddy reload` (mulus, tanpa putus).
#   6. Simpan state, lalu hentikan warna lama (untuk rollback cepat).
#
# Jika langkah 2-4 gagal, warna lama tetap melayani — deploy dibatalkan tanpa
# downtime. DB (Postgres) berada DI LUAR siklus ini dan tidak pernah disentuh.
#
# Pemakaian:
#   ./scripts/deploy.sh --tag <git-sha>
#   ./scripts/deploy.sh --tag <git-sha> --color blue   # paksa warna target
#   HEALTH_TIMEOUT=180 ./scripts/deploy.sh --tag <sha> # timeout health lebih longgar
#
# Prasyarat di server: Docker + Compose plugin, folder deploy/ terisi, deploy/.env
# sudah diisi (lihat env.example). Untuk menarik image privat, ekspor
# GHCR_USER + GHCR_TOKEN (atau login `docker login ghcr.io` sekali secara manual).

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # -> folder deploy/

readonly COMPOSE_FILE="docker-compose.yml"
readonly STATE_DIR="state"
readonly CADDY_DIR="caddy"
readonly HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-120}"

TAG=""
COLOR=""

usage() {
  grep '^#' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) TAG="${2:-}"; shift 2;;
    --color) COLOR="${2:-}"; shift 2;;
    -h|--help) usage 0;;
    *) echo "Opsi tidak dikenal: $1" >&2; usage 2;;
  esac
done

[[ -f "$COMPOSE_FILE" ]] || { echo "ERROR: $COMPOSE_FILE tidak ditemukan." >&2; exit 1; }
[[ -f .env ]] || { echo "ERROR: deploy/.env belum ada. Salin dari env.example." >&2; exit 1; }
if [[ -z "$TAG" ]]; then
  echo "ERROR: --tag <git-sha> wajib diisi." >&2
  usage 2
fi
if [[ -n "$COLOR" && "$COLOR" != "blue" && "$COLOR" != "green" ]]; then
  echo "ERROR: --color harus 'blue' atau 'green'." >&2; exit 2
fi

dc() { docker compose -f "$COMPOSE_FILE" "$@"; }

# Login GHCR bila kredensial disediakan (untuk image privat).
if [[ -n "${GHCR_USER:-}" && -n "${GHCR_TOKEN:-}" ]]; then
  echo "==> Login ke GHCR sebagai $GHCR_USER"
  echo "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin >/dev/null
fi

mkdir -p "$STATE_DIR" "$CADDY_DIR"

active_color="$(cat "$STATE_DIR/active_color" 2>/dev/null || true)"
active_tag="$(cat "$STATE_DIR/active_tag" 2>/dev/null || true)"

if [[ -z "$COLOR" ]]; then
  if [[ "$active_color" == "blue" ]]; then COLOR=green; else COLOR=blue; fi
fi

old_color="$active_color"
old_tag="$active_tag"

echo "==> Deploy tag '$TAG'"
echo "    warna aktif sekarang : ${active_color:-<belum ada>} (${active_tag:-<none>})"
echo "    warna target         : $COLOR"

# Tag tiap warna: target = TAG baru, warna lain dibiarkan pada tag sebelumnya.
if [[ "$COLOR" == "blue" ]]; then
  export IMAGE_BLUE="$TAG"
  export IMAGE_GREEN="${old_tag:-latest}"
else
  export IMAGE_GREEN="$TAG"
  export IMAGE_BLUE="${old_tag:-latest}"
fi
# Compose membaca .env sendiri, tetapi kita ekspor keduanya agar nilai yang
# dipakai skrip dan compose selalu sama (dan bisa divalidasi lebih awal).
if [[ -z "${IMAGE_PREFIX:-}" ]]; then
  IMAGE_PREFIX="$(grep -E '^IMAGE_PREFIX=' .env | tail -1 | cut -d= -f2- || true)"
fi
export REGISTRY="${REGISTRY:-ghcr.io}"
export IMAGE_PREFIX="${IMAGE_PREFIX:?set IMAGE_PREFIX di deploy/.env (mis. user/jobradar)}"

echo "==> [1/6] Menyiapkan database (selalu hidup, di luar blue-green)"
dc up -d db

echo "==> [2/6] Menarik image $COLOR"
dc pull "api-$COLOR" "web-$COLOR"

echo "==> [3/6] Menjalankan container $COLOR"
dc up -d "api-$COLOR" "web-$COLOR"

wait_healthy() {
  local svc="$1" waited=0 cid status
  while :; do
    cid="$(dc ps -q "$svc" 2>/dev/null || true)"
    if [[ -n "$cid" ]]; then
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo unknown)"
    else
      status="missing"
    fi
    case "$status" in
      healthy) echo "    [ok] $svc sehat"; return 0;;
      exited|dead|missing) echo "    [fail] $svc status: $status"; return 1;;
    esac
    if (( waited >= HEALTH_TIMEOUT )); then
      echo "    [fail] $svc timeout ${HEALTH_TIMEOUT}s (status: $status)"; return 1
    fi
    sleep 3; waited=$((waited + 3))
  done
}

echo "==> [4/6] Menunggu healthcheck $COLOR"
if ! wait_healthy "api-$COLOR"; then
  echo "--- log api-$COLOR ---" >&2; dc logs --tail 80 "api-$COLOR" >&2 || true
  echo "Deploy DIBATALKAN. Warna lama (${old_color:-<belum ada>}) tetap melayani." >&2
  exit 1
fi
if ! wait_healthy "web-$COLOR"; then
  echo "--- log web-$COLOR ---" >&2; dc logs --tail 80 "web-$COLOR" >&2 || true
  echo "Deploy DIBATALKAN. Warna lama (${old_color:-<belum ada>}) tetap melayani." >&2
  exit 1
fi

echo "==> [5/6] Mengalihkan trafik Caddy ke web-$COLOR"
sed "s/__UPSTREAM__/web-$COLOR/g" "$CADDY_DIR/Caddyfile.template" > "$CADDY_DIR/Caddyfile"
dc up -d caddy
if ! dc exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile; then
  echo "    reload gagal; me-restart caddy (traffic sempat terputus sekejap)" >&2
  dc restart caddy
fi

# State ditulis SETELAH switch berhasil.
if [[ "$COLOR" != "$old_color" ]]; then
  printf '%s\n' "$old_color" > "$STATE_DIR/previous_color"
  printf '%s\n' "$old_tag"   > "$STATE_DIR/previous_tag"
fi
printf '%s\n' "$COLOR" > "$STATE_DIR/active_color"
printf '%s\n' "$TAG"   > "$STATE_DIR/active_tag"

echo "==> [6/6] Merapikan warna lama"
if [[ -n "$old_color" && "$old_color" != "$COLOR" ]]; then
  dc stop "api-$old_color" "web-$old_color" || true
  echo "    $old_color dihentikan. Rollback: ./scripts/rollback.sh"
fi

web_domain="$(grep -E '^WEB_DOMAIN=' .env | tail -1 | cut -d= -f2- || true)"
if [[ -n "$web_domain" ]]; then
  echo "==> Smoke test https://$web_domain/login"
  if curl -fsS --max-time 15 "https://$web_domain/login" -o /dev/null; then
    echo "    [ok] halaman login merespons"
  else
    echo "    [warn] smoke test gagal (DNS/TLS mungkin belum siap) — cek manual."
  fi
fi

echo
echo "✔ Deploy selesai: $COLOR @ $TAG"
