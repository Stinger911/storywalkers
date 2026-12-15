"""Check the optimized format GIFs against ill2_2.gif and their unoptimized renders.

usage: python verify_gifs.py <ill2_2.gif> <dir with NAME.gif and NAME.ref.gif>
Exits non-zero unless every GIF has ill2_2's frame count, delays and loop, uses only ill2_2's
colours, decodes to exactly its unoptimized render, and leaves the desk (below the cards) untouched."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
DESK_Y = 215


def frames(path):
    im, out, dur = Image.open(path), [], []
    try:
        while True:
            out.append(np.array(im.convert("RGB")))
            dur.append(im.info.get("duration"))
            im.seek(im.tell() + 1)
    except EOFError:
        pass
    return np.stack(out), dur, im.info.get("loop")


orig, dur, _ = frames(SRC)
colours_src = set(map(tuple, np.unique(orig.reshape(-1, 3), axis=0)))
ok = True
for n in ("talking_head", "no_face", "dynaic_shooting"):
    gif = OUT / f"{n}.gif"
    f, d, loop = frames(gif)
    ref, _, _ = frames(OUT / f"{n}.ref.gif")
    same = f.shape == ref.shape and bool((f == ref).all())
    colours_ok = set(map(tuple, np.unique(f.reshape(-1, 3), axis=0))) <= colours_src
    desk = int((f[:, DESK_Y:] != orig[:, DESK_Y:]).any(3).sum()) if f.shape == orig.shape else -1
    good = same and d == dur and loop == 0 and colours_ok and desk == 0
    ok &= good
    print(f"{n}: {gif.stat().st_size} bytes, {len(f)} frames, delays match {d == dur}, loop {loop}, "
          f"pixels == render {same}, colours ok {colours_ok}, desk px changed {desk}")
sys.exit(0 if ok else 1)
