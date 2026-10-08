#!/usr/bin/env bash
#
# JobRadar — rollback ke warna & tag sebelumnya.
#
# Mengembalikan trafik ke warna yang dihentikan oleh `deploy.sh` terakhir, lalu
# menghentikan warna yang sedang aktif. Ini memakai jalur deploy yang sama
# (pull → start → healthcheck → switch), jadi rollback juga tanpa downtime.
#
# Pemakaian (dari folder deploy/):
#   ./scripts/rollback.sh

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # -> folder deploy/

readonly STATE_DIR="state"

prev_color="$(cat "$STATE_DIR/previous_color" 2>/dev/null || true)"
prev_tag="$(cat "$STATE_DIR/previous_tag" 2>/dev/null || true)"

if [[ -z "$prev_color" || -z "$prev_tag" ]]; then
  echo "ERROR: tidak ada state rollback (belum pernah switch warna)." >&2
  echo "State tersimpan di $STATE_DIR/previous_color & previous_tag." >&2
  exit 1
fi

echo "==> Rollback ke warna '$prev_color' @ '$prev_tag'"
exec ./scripts/deploy.sh --color "$prev_color" --tag "$prev_tag"
