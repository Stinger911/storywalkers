"""Copy ill2_2's per-frame delays into the ffmpeg-encoded GIFs, then verify them against the
reference render: same frames, same delays, loop forever, only ill2_2 palette colours, desk untouched."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])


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


def gce_offsets(b):
    i = 13
    if b[10] & 0x80:
        i += 3 * 2 ** ((b[10] & 7) + 1)
    offs = []
    while i < len(b):
        t = b[i]
        if t == 0x21:
            if b[i + 1] == 0xF9:
                offs.append(i)
            j = i + 2
            while b[j]:
                j += b[j] + 1
            i = j + 1
        elif t == 0x2C:
            fl, j = b[i + 9], i + 10
            if fl & 0x80:
                j += 3 * 2 ** ((fl & 7) + 1)
            j += 1
            while b[j]:
                j += b[j] + 1
            i = j + 1
        elif t == 0x3B:
            break
        else:
            raise ValueError(f"unexpected block {t:#x} at {i}")
    return offs


orig, dur, _ = frames(SRC)
pal = set(map(tuple, np.array(Image.open(SRC).getpalette()[:768]).reshape(-1, 3)))
ok = True
for n in ("talking_head", "no_face", "dynaic_shooting"):
    gif = OUT / f"{n}.gif"
    b = bytearray(gif.read_bytes())
    offs = gce_offsets(b)
    assert len(offs) == len(dur), (n, len(offs), len(dur))
    for o, d in zip(offs, dur):
        cs = d // 10
        b[o + 4], b[o + 5] = cs & 255, cs >> 8
    gif.write_bytes(b)
    f, d2, loop = frames(gif)
    ref, _, _ = frames(OUT / f"{n}_pil.gif")
    same = bool((f == ref).all())
    colours = set(map(tuple, f.reshape(-1, 3)))
    desk = int((f[:, 215:] != orig[:, 215:]).any(3).sum())
    good = same and d2 == dur and loop == 0 and colours <= pal and desk == 0
    ok &= good
    print(f"{n}: {len(b)} bytes, {len(f)} frames, delays match {d2 == dur}, loop {loop}, "
          f"pixels == reference {same}, palette ok {colours <= pal}, desk px changed {desk}")
sys.exit(0 if ok else 1)
