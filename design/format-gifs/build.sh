#!/bin/bash
# Rebuild frontend/public/start/anim/{talking_head,no_face,dynaic_shooting}.gif from ill2_2.gif and
# the icon sheets in this folder. Needs gifsicle and uv (Python deps go into a throwaway env).
#   design/format-gifs/build.sh            # writes the three GIFs into the anim folder
set -euo pipefail
command -v gifsicle >/dev/null || { echo "gifsicle not found (https://www.lcdf.org/gifsicle/)" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
ANIM="$HERE/../../frontend/public/start/anim"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
PY=(uv run -q -p 3.12 --with numpy --with pillow --with opencv-python-headless python)

"${PY[@]}" "$HERE/build_format_gifs.py" "$ANIM" "$HERE" "$OUT" | grep -E "failures" || true
for n in talking_head no_face dynaic_shooting; do
  cp "$OUT/$n.gif" "$OUT/$n.ref.gif"
  gifsicle -O3 --batch "$OUT/$n.gif"     # lossless: changed areas only, 4-colour table
done
"${PY[@]}" "$HERE/verify_gifs.py" "$ANIM/ill2_2.gif" "$OUT"
for n in talking_head no_face dynaic_shooting; do cp "$OUT/$n.gif" "$ANIM/$n.gif"; done
echo "wrote $ANIM/{talking_head,no_face,dynaic_shooting}.gif"
