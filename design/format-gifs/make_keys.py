"""How keys/ was made: the redrawn scenes, fitted to the main illustrations' 788x342 frame and colours.

usage: python make_keys.py <workdir>
The inputs are the full-size AI redraws (about 1700x940 each, not kept in the repo; see README):
live_r1b.png live_r2.png live_r3.png live_r4.png (4 scenes), th_r1b.png th_r2.png th_r3.png
th_r4.png (one desk, different poses), nf_r1.png (voiceover desk). Writes <workdir>/keys/<name>_<i>.png
(788x342, only the 4 colours of ill*.gif). Talking-head poses are aligned to th_r1b and only the girl is
taken from them; the voiceover's waveform, timer and progress bar are drawn here."""
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

D = Path(sys.argv[1])
K = D / "keys"
K.mkdir(exist_ok=True)
W, H = 788, 342
CONTENT_H = 322                      # the main scenes fill ~322 of 342 px vertically
PAL = np.array([[254, 254, 254], [0, 0, 0], [133, 133, 133], [249, 6, 6]], np.uint8)


def to4(rgb):
    a = rgb.astype(float)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    out = np.zeros(a.shape[:2], np.uint8)
    out[lum < 200] = 2
    out[lum < 110] = 1
    out[(r - np.maximum(g, b)) > 60] = 3
    return PAL[out]


def ink_bbox(a, thr=230):
    ys, xs = np.nonzero(a.min(2) < thr)
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def place(a, box):
    """Crop a (RGB array) to box, scale to fit CONTENT_H x (W-40), centre on white, map to 4 colours."""
    x0, y0, x1, y1 = box
    a = a[y0:y1, x0:x1]
    h, w = a.shape[:2]
    s = min(CONTENT_H / h, (W - 40) / w)
    im = Image.fromarray(a).resize((round(w * s), round(h * s)), Image.LANCZOS)
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    canvas.paste(im, ((W - im.width) // 2, (H - im.height) // 2))
    return to4(np.array(canvas))


def load(name):
    return np.array(Image.open(D / name).convert("RGB"))


def save(a, name):
    Image.fromarray(a).save(K / name)


# --- live: four different scenes, each framed on its own ink ------------------------------------
for i, f in enumerate(["live_r1b.png", "live_r2.png", "live_r3.png", "live_r4.png"], 1):
    a = load(f)
    save(place(a, ink_bbox(a)), f"live_{i}.png")


# --- talking head: one desk, the girl's pose changes ---------------------------------------------
def align(src, dst):
    """Warp src onto dst (similarity transform from ORB matches, RANSAC)."""
    g1 = cv2.cvtColor(src, cv2.COLOR_RGB2GRAY)
    g2 = cv2.cvtColor(dst, cv2.COLOR_RGB2GRAY)
    orb = cv2.ORB_create(6000)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    m = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(d1, d2)
    p1 = np.float32([k1[x.queryIdx].pt for x in m])
    p2 = np.float32([k2[x.trainIdx].pt for x in m])
    M, inl = cv2.estimateAffinePartial2D(p1, p2, method=cv2.RANSAC, ransacReprojThreshold=3)
    print("align", M.round(3).tolist(), "inliers", int(inl.sum()), "/", len(m))
    return cv2.warpAffine(src, M, (dst.shape[1], dst.shape[0]), flags=cv2.INTER_LINEAR,
                          borderValue=(255, 255, 255))


base = load("th_r1b.png")
Hh, Ww = base.shape[:2]
# The girl (with mic arm and sound marks); everything else comes from the base frame.
# Boxes in % of the frame: head and torso (right of the shelf), shoulders/arms down to the desk, and
# the space above the laptop where a gesturing hand goes.
mask = np.zeros((Hh, Ww), np.float32)
for x0, x1, y0, y1 in ((0.335, 0.63, 0.0, 0.56), (0.29, 0.64, 0.56, 0.90), (0.63, 0.75, 0.22, 0.585)):
    mask[int(y0 * Hh):int(y1 * Hh), int(x0 * Ww):int(x1 * Ww)] = 1
mask = cv2.GaussianBlur(mask, (0, 0), 5)[..., None]
box = ink_bbox(base)
save(place(base, box), "th_1.png")
for i, f in enumerate(["th_r2.png", "th_r3.png", "th_r4.png"], 2):
    al = align(load(f), base)
    comp = (al * mask + base * (1 - mask)).astype(np.uint8)
    save(place(comp, box), f"th_{i}.png")


# --- voiceover: one desk; waveform, timer and progress change -------------------------------------
nf = load("nf_r1.png")
WAVE = (585, 1213, 486, 548)          # x0, x1, y0, y1 in nf_r1.png (measured)
TIMER = (800, 1006, 588, 622)
PROG = (580, 1215, 630, 656)
FONT = "/usr/share/fonts/truetype/lato/Lato-Semibold.ttf"
SS = 4                                 # supersampling for smooth strokes


def draw_state(k, n):
    a = nf.copy()
    for x0, x1, y0, y1 in (WAVE, TIMER, PROG):
        a[y0:y1, x0:x1] = 255
    x0, x1, y0, y1 = WAVE
    layer = Image.new("RGB", ((x1 - x0) * SS, (y1 - y0) * SS), (255, 255, 255))
    dr = ImageDraw.Draw(layer)
    rng = np.random.default_rng(7 + k)
    nb = 55
    xs = np.linspace(4, x1 - x0 - 4, nb)
    # speech-like envelope: quiet edges, louder active window that moves right state by state
    centre = 0.30 + 0.40 * k / max(n - 1, 1)
    t = np.linspace(0, 1, nb)
    env = 0.12 + 0.88 * np.exp(-((t - centre) / 0.13) ** 2)
    hts = env * (0.45 + 0.55 * rng.random(nb))
    for x, h, tt in zip(xs, hts, t):
        hh = max(h * (y1 - y0 - 6) / 2, 2.5)
        cy = (y1 - y0) / 2
        col = (249, 6, 6) if abs(tt - centre) < 0.16 else (0, 0, 0)
        dr.line([(x * SS, (cy - hh) * SS), (x * SS, (cy + hh) * SS)], fill=col, width=5 * SS)
    a[y0:y1, x0:x1] = np.array(layer.resize((x1 - x0, y1 - y0), Image.LANCZOS))
    # timer
    x0, x1, y0, y1 = TIMER
    secs = 2 + 2 * k
    txt = f"00:{secs:02d} / 03:27"
    font = ImageFont.truetype(FONT, 30 * SS)
    layer = Image.new("RGB", ((x1 - x0) * SS, (y1 - y0) * SS), (255, 255, 255))
    dr = ImageDraw.Draw(layer)
    bb = dr.textbbox((0, 0), txt, font=font)
    dr.text((((x1 - x0) * SS - (bb[2] - bb[0])) / 2 - bb[0], ((y1 - y0) * SS - (bb[3] - bb[1])) / 2 - bb[1]),
            txt, font=font, fill=(0, 0, 0))
    a[y0:y1, x0:x1] = np.array(layer.resize((x1 - x0, y1 - y0), Image.LANCZOS))
    # progress bar with knob
    x0, x1, y0, y1 = PROG
    layer = Image.new("RGB", ((x1 - x0) * SS, (y1 - y0) * SS), (255, 255, 255))
    dr = ImageDraw.Draw(layer)
    cy = (y1 - y0) / 2 * SS
    kx = (73 + 16 * k) * SS
    dr.line([(8 * SS, cy), ((x1 - x0 - 8) * SS, cy)], fill=(0, 0, 0), width=3 * SS)
    dr.line([(8 * SS, cy), (kx, cy)], fill=(249, 6, 6), width=6 * SS)
    r = 8 * SS
    dr.ellipse([kx - r, cy - r, kx + r, cy + r], fill=(255, 255, 255), outline=(0, 0, 0), width=3 * SS)
    a[y0:y1, x0:x1] = np.array(layer.resize((x1 - x0, y1 - y0), Image.LANCZOS))
    return a


box = ink_bbox(nf)
NF_STATES = 5
for k in range(NF_STATES):
    a = draw_state(k, NF_STATES)
    save(place(a, box), f"nf_{k + 1}.png")
print("keys written to", K)
