#!/bin/bash
# Rebuild frontend/public/start/anim/{talking_head,no_face,dynaic_shooting}.gif from ill2_2.gif and
# the icon sheets in this folder. Needs ffmpeg and uv (Python deps are pulled into a throwaway env).
#   design/format-gifs/build.sh            # writes the three GIFs into the anim folder
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ANIM="$HERE/../../frontend/public/start/anim"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
PY=(uv run -q -p 3.12 --with numpy --with pillow --with opencv-python-headless python)

"${PY[@]}" "$HERE/build_format_gifs.py" "$ANIM" "$HERE" "$OUT" | grep -E 'failures' || true
for n in talking_head no_face dynaic_shooting; do
  head -n -1 "$OUT/$n.concat" > "$OUT/$n.concat2"   # last line repeats the final frame
  ffmpeg -v error -y -f concat -safe 0 -i "$OUT/$n.concat2" -i "$OUT/palette.png" \
    -lavfi "paletteuse=dither=none:diff_mode=rectangle" -fps_mode passthrough -loop 0 "$OUT/$n.gif"
done
"${PY[@]}" "$HERE/fix_delays_verify.py" "$ANIM/ill2_2.gif" "$OUT"
for n in talking_head no_face dynaic_shooting; do cp "$OUT/$n.gif" "$ANIM/$n.gif"; done
echo "wrote $ANIM/{talking_head,no_face,dynaic_shooting}.gif"
