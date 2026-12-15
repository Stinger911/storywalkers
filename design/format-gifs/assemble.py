"""Assemble key frames into looping GIFs with dissolves, in the main illustrations' colours.

usage: python assemble.py <keys_dir> <out_dir>
Each GIF loops in 6 s: every key frame holds, then dissolves into the next over 0.35 s (5 blend
frames at ~14 fps; more frames make full-scene dissolves much larger). Key frames use only the 4 colours
of ill*.gif; blend frames use exact k/6 mixes of those colours, so no dithering is needed."""
import itertools
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

KEYS, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
BASE = np.array([[254, 254, 254], [0, 0, 0], [133, 133, 133], [249, 6, 6]], float)
STEPS = 6
LOOP_MS = 6000
FADE_DELAYS = [70] * (STEPS - 1)                             # 5 blend frames, 350 ms

pal = [tuple(c) for c in BASE.astype(int)]
for i, j in itertools.permutations(range(4), 2):
    for k in range(1, STEPS):
        t = k / STEPS
        pal.append(tuple(np.round(BASE[i] * (1 - t) + BASE[j] * t).astype(int)))
pal = list(dict.fromkeys(pal))
palimg = Image.new("P", (1, 1))
flat = [v for c in pal for v in c]
palimg.putpalette(flat + [0] * (768 - len(flat)))

codes = np.array([r << 16 | g << 8 | b for r, g, b in pal])
order = np.argsort(codes)


def to_p(f):
    """Exact palette lookup (every pixel is one of the palette colours by construction)."""
    f = f.astype(np.int64)
    c = f[..., 0] << 16 | f[..., 1] << 8 | f[..., 2]
    pos = np.searchsorted(codes[order], c)
    idx = order[np.clip(pos, 0, len(order) - 1)]
    assert (codes[idx] == c).all(), "colour outside the palette"
    im = Image.fromarray(idx.astype(np.uint8), "P")
    im.putpalette(palimg.getpalette())
    return im


GIFS = {"dynaic_shooting": "live", "talking_head": "th", "no_face": "nf"}
for name, prefix in GIFS.items():
    keys = [np.array(Image.open(p).convert("RGB")).astype(float)
            for p in sorted(KEYS.glob(f"{prefix}_[0-9].png"))]
    n = len(keys)
    hold = LOOP_MS // n - sum(FADE_DELAYS)
    frames, delays = [], []
    for i in range(n):
        a, b = keys[i], keys[(i + 1) % n]
        frames.append(a)
        delays.append(hold)
        for k, d in zip(range(1, STEPS), FADE_DELAYS):
            t = k / STEPS
            frames.append(np.round(a * (1 - t) + b * t))
            delays.append(d)
    q = [to_p(f) for f in frames]
    # exactness: every frame maps back to its own pixels
    for f, qi in zip(frames, q):
        assert (np.array(qi.convert("RGB")) == f.astype(np.uint8)).all(), name
    dst = OUT / f"{name}.gif"
    q[0].save(dst, save_all=True, append_images=q[1:], duration=delays, loop=0, disposal=1)
    subprocess.run(["gifsicle", "-O3", "--batch", str(dst)], check=True)
    # the optimized file must decode to exactly these frames, delays and loop
    im = Image.open(dst)
    for i, (f, d) in enumerate(zip(frames, delays)):
        im.seek(i)
        assert (np.array(im.convert("RGB")) == f.astype(np.uint8)).all(), (name, i)
        assert im.info["duration"] == d, (name, i, im.info["duration"], d)
    assert im.n_frames == len(frames) and im.info.get("loop") == 0, name
    print(f"{name}: {n} keys, {len(q)} frames, {sum(delays)} ms, {dst.stat().st_size} bytes")
