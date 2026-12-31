#!/bin/bash
# Rebuild frontend/public/start/anim/{dynaic_shooting,talking_head,no_face}.gif from keys/.
# Needs gifsicle and uv (Python deps go into a throwaway env).
#   design/format-gifs/build.sh
set -euo pipefail
command -v gifsicle >/dev/null || { echo "gifsicle not found (https://www.lcdf.org/gifsicle/)" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
ANIM="$HERE/../../frontend/public/start/anim"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

uv run -q -p 3.12 --with numpy --with pillow python "$HERE/assemble.py" "$HERE/keys" "$OUT"
for n in dynaic_shooting talking_head no_face; do cp "$OUT/$n.gif" "$ANIM/$n.gif"; done
echo "wrote $ANIM/{dynaic_shooting,talking_head,no_face}.gif"
