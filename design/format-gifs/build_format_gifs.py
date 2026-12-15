"""Rebuild the topic-format GIFs (talking_head, no_face, dynaic_shooting) from ill2_2.gif.

The ten main illustrations share one animated desk scene and differ only in the floating cards.
This keeps ill2_2's frames, motion, timing and palette, and swaps the icon inside each of the six
floating cards for a format-specific icon (from a generated icon sheet), moved with the card's own
per-frame affine motion (tracked with OpenCV ECC).

usage: python build_format_gifs.py <anim_dir> <icon_sheet_dir> <out_dir>
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ANIM, SHEETS, OUT = (Path(p) for p in sys.argv[1:4])
OUT.mkdir(parents=True, exist_ok=True)

# Approximate card boxes in ill2_2 frame 0 (x0, x1, y0, y1), left-to-right reading order of the sheet.
CARDS = {
    "landscape": (95, 205, 45, 122),
    "gamepad": (233, 322, 35, 100),
    "dumbbell": (443, 545, 33, 106),
    "camera": (178, 290, 135, 200),
    "chart": (485, 590, 118, 190),
    "cat": (583, 688, 50, 125),
}
INNER_MARGIN = 3      # px kept inside the card outline when blanking the old icon
ICON_PAD = 4          # extra px between the new icon and the card outline
SEARCH = 16           # window margin around a card for tracking
ANGLE_STEP = 1.0      # degrees; icon rotation is snapped to this (see snap())


def load_gif(path):
    im = Image.open(path)
    frames, durations = [], []
    try:
        while True:
            frames.append(np.array(im.convert("RGB")))
            durations.append(im.info.get("duration", 30))
            im.seek(im.tell() + 1)
    except EOFError:
        pass
    pal = Image.open(path)
    return np.stack(frames), durations, pal


def card_rect(gray0, box):
    """Rotated rectangle of a card: the enclosed white regions inside its outline (all of them, since
    an icon's lines can split the inside, as the landscape's hills do), grown by the outline width.
    Hair or sparkles touching the outline don't count: only regions centred inside the box do."""
    x0, x1, y0, y1 = box
    e = 10
    crop = gray0[y0 - e:y1 + e, x0 - e:x1 + e]
    white = (crop >= 140).astype(np.uint8)
    n, lab, stats, cents = cv2.connectedComponentsWithStats(white, connectivity=4)
    Hc, Wc = white.shape
    keep = np.zeros(white.shape, np.uint8)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        cx, cy = cents[i]
        if x == 0 or y == 0 or x + w >= Wc or y + h >= Hc or area < 40:
            continue                          # outside the card, or a speck
        if not (e <= cx < Wc - e and e <= cy < Hc - e):
            continue
        keep[lab == i] = 1
    keep = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    ys, xs = np.nonzero(keep)
    hull = cv2.convexHull(np.column_stack([xs, ys]).astype(np.float32))
    (cx, cy), (w, h), ang = cv2.minAreaRect(hull)
    return ((cx + x0 - e, cy + y0 - e), (w + 3, h + 3), ang)


def track(gray, rect):
    """Per-frame 2x3 affine mapping frame-0 coordinates of this card to frame t."""
    pts = cv2.boxPoints(rect)
    x0, y0 = np.floor(pts.min(0)).astype(int) - SEARCH
    x1, y1 = np.ceil(pts.max(0)).astype(int) + SEARCH
    x0, y0 = max(x0, 0), max(y0, 0)
    H, W = gray.shape[1:]
    x1, y1 = min(x1, W), min(y1, H)
    ref = cv2.GaussianBlur(gray[0, y0:y1, x0:x1], (5, 5), 0)
    mask = np.zeros(ref.shape, np.uint8)
    cv2.fillConvexPoly(mask, (pts - [x0, y0]).astype(np.int32), 1)
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    # The girl's hair overlaps some cards and moves on its own: leave solid black areas out of the
    # match (erosion drops the card's thin lines, so only solid fills survive as "not card").
    solid = cv2.erode((gray[0, y0:y1, x0:x1] < 100).astype(np.uint8), np.ones((5, 5), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(solid)
    big = np.zeros_like(solid)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] > 120:
            big[lab == i] = 1
    mask[cv2.dilate(big, np.ones((15, 15), np.uint8)) > 0] = 0
    warps, prev = [], np.eye(2, 3, dtype=np.float32)
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 200, 1e-5)
    fails = 0
    for t in range(gray.shape[0]):
        cur = cv2.GaussianBlur(gray[t, y0:y1, x0:x1], (5, 5), 0)
        w = prev.copy()
        try:
            # template = frame t, input = frame 0 (masked to the card): W maps t -> 0.
            _, w = cv2.findTransformECC(cur, ref, w, cv2.MOTION_AFFINE, crit, mask, 5)
            # A floating card only drifts and tilts a little: reject shears/scales ECC invents.
            sx, sy = np.hypot(*w[:, 0]), np.hypot(*w[:, 1])
            if not (0.95 < sx < 1.05 and 0.95 < sy < 1.05 and abs(float(w[:, 0] @ w[:, 1])) < 0.05):
                raise cv2.error("implausible warp")
        except cv2.error:
            fails += 1
            w = prev.copy()
        prev = w
        inv = cv2.invertAffineTransform(w)          # 0 -> t, crop coordinates
        T = np.vstack([inv, [0, 0, 1]])
        S = np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1]], np.float32)
        Sinv = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], np.float32)
        warps.append((S @ T @ Sinv)[:2])
    return np.array(warps), fails


def icons_from_sheet(path):
    """Six icons from a 3x2 sheet, each cropped to its ink bbox, as RGB arrays on white."""
    img = np.array(Image.open(path).convert("RGB"))
    H, W = img.shape[:2]
    out = []
    for r in range(2):
        for c in range(3):
            cell = img[r * H // 2:(r + 1) * H // 2, c * W // 3:(c + 1) * W // 3]
            ink = (cell.min(axis=2) < 200)
            n, lab, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8))
            keep = np.zeros_like(ink)
            for i in range(1, n):
                if stats[i, cv2.CC_STAT_AREA] > 30:
                    keep |= lab == i
            ys, xs = np.nonzero(keep)
            p = 4
            crop = cell[max(ys.min() - p, 0):ys.max() + p, max(xs.min() - p, 0):xs.max() + p]
            out.append(crop)
    return out


def card_frame(rect):
    """Affine map from card-local pixels (x right, y down, 0..iw x 0..ih) to frame-0 pixels.

    Built from the box's edge vectors, so the icon is never upside down or sideways whatever
    angle convention minAreaRect uses: u runs along the long edge pointing right, v points down."""
    pts = cv2.boxPoints(rect)
    edges = [pts[(i + 1) % 4] - pts[i] for i in range(4)]
    lens = [float(np.hypot(*e)) for e in edges]
    long_i = int(np.argmax(lens))
    u = edges[long_i] / lens[long_i]
    if u[0] < 0:
        u = -u
    v = np.array([-u[1], u[0]])
    if v[1] < 0:
        v = -v
    rw, rh = max(lens), min(lens)
    iw, ih = int(rw) - 2 * INNER_MARGIN, int(rh) - 2 * INNER_MARGIN
    c = pts.mean(0)
    o = c - u * iw / 2 - v * ih / 2
    R = np.array([[u[0], v[0], o[0]], [u[1], v[1], o[1]]], np.float32)
    return R, iw, ih


def snap(A, iw, ih):
    """Card-local -> frame affine, snapped to a rigid motion with the card centre on whole pixels and
    the angle on ANGLE_STEP. The scene's cards drift slowly, so the exact warp re-samples the icon
    every frame and its edge pixels flicker, which costs GIF bytes; snapped, the icon's pixels only
    change when the card has moved a whole pixel (<= 0.5 px off its outline: invisible)."""
    ang = np.degrees(np.arctan2(A[1, 0], A[0, 0]))
    ang = np.radians(round(ang / ANGLE_STEP) * ANGLE_STEP)
    c, s = np.cos(ang), np.sin(ang)
    centre = A[:2, :2] @ [iw / 2, ih / 2] + A[:2, 2]
    centre = np.round(centre)
    lin = np.array([[c, -s], [s, c]])
    return np.hstack([lin, (centre - lin @ [iw / 2, ih / 2])[:, None]]).astype(np.float32)


def fit_icon(icon, w, h):
    ih, iw = icon.shape[:2]
    s = min(w / iw, h / ih)
    nw, nh = max(int(round(iw * s)), 1), max(int(round(ih * s)), 1)
    # The sheet is drawn ~7x larger than the card: thicken its ink first so lines land at the
    # ~1.5 px weight of the scene's own card icons instead of hairlines.
    k = int(round(0.9 / s)) | 1
    if k > 1:
        icon = cv2.erode(icon, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    small = np.array(Image.fromarray(icon).resize((nw, nh), Image.LANCZOS))
    canvas = np.full((h, w, 3), 255, np.uint8)
    oy, ox = (h - nh) // 2, (w - nw) // 2
    canvas[oy:oy + nh, ox:ox + nw] = small
    return canvas


def main():
    frames, durations, palsrc = load_gif(ANIM / "ill2_2.gif")
    gray = np.stack([cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) for f in frames]).astype(np.float32)
    N, H, W = gray.shape
    rects = {k: card_rect(gray[0], b) for k, b in CARDS.items()}
    tracks, report = {}, {}
    for k, r in rects.items():
        tracks[k], fails = track(gray, r)
        d = tracks[k][:, :, 2]
        report[k] = {"rect": [list(map(float, r[0])), list(map(float, r[1])), float(r[2])],
                     "ecc_failures": fails, "dx": [float(d[:, 0].min()), float(d[:, 0].max())],
                     "dy": [float(d[:, 1].min()), float(d[:, 1].max())],
                     "rot_deg": [float(np.degrees(np.arctan2(tracks[k][:, 1, 0], tracks[k][:, 0, 0])).min()),
                                 float(np.degrees(np.arctan2(tracks[k][:, 1, 0], tracks[k][:, 0, 0])).max())]}
    print(json.dumps(report, indent=1))
    dbg = frames[0].copy()
    for r in rects.values():
        cv2.polylines(dbg, [cv2.boxPoints(r).astype(np.int32)], True, (0, 160, 255), 1)
    Image.fromarray(dbg).save(OUT / "rects_f0.png")

    # Interior of each card in frame-0 coordinates: an axis-aligned patch in the card's own frame.
    palimg = Image.new("P", (1, 1))
    palimg.putpalette(palsrc.getpalette())

    for name in ("talking_head", "no_face", "dynaic_shooting"):
        icons = icons_from_sheet(SHEETS / f"icons_{name}.webp")
        out_frames = []
        for t in range(N):
            f = frames[t].copy()
            # The girl's hair sits in front of some cards: keep her pixels (solid black fills plus
            # the strands right next to them) and put the new icons behind her.
            dark = (gray[t] < 128).astype(np.uint8)
            solid = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
            # Only the girl's big fills (hair, top): icons have solid parts too (camera body, weights).
            n_s, lab_s, st_s, _ = cv2.connectedComponentsWithStats(solid)
            big = np.isin(lab_s, [i for i in range(1, n_s) if st_s[i, cv2.CC_STAT_AREA] > 1500])
            girl = (dark & cv2.dilate(big.astype(np.uint8), np.ones((9, 9), np.uint8))).astype(bool)
            girl = cv2.dilate(girl.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
            for (k, rect), icon in zip(rects.items(), icons):
                R, iw, ih = card_frame(rect)
                # card-local (0..iw, 0..ih) -> frame 0 -> frame t
                A = snap(np.vstack([tracks[k][t], [0, 0, 1]]) @ np.vstack([R, [0, 0, 1]]), iw, ih)
                blank = np.full((ih, iw), 255, np.uint8)
                m = cv2.warpAffine(blank, A, (W, H), flags=cv2.INTER_LINEAR, borderValue=0)
                f[(m > 128) & ~girl] = 255
                patch = fit_icon(icon, iw - 2 * ICON_PAD, ih - 2 * ICON_PAD)
                patch = cv2.copyMakeBorder(patch, ICON_PAD, ICON_PAD, ICON_PAD, ICON_PAD,
                                           cv2.BORDER_CONSTANT, value=(255, 255, 255))
                warped = cv2.warpAffine(patch, A, (W, H), flags=cv2.INTER_LINEAR,
                                        borderValue=(255, 255, 255))
                warped[girl] = 255
                f = np.minimum(f, warped)
            out_frames.append(Image.fromarray(f).quantize(palette=palimg, dither=Image.Dither.NONE))
        # Plain full frames; build.sh runs gifsicle -O3, which crops each frame to its changed area,
        # makes unchanged pixels transparent and shrinks the colour table to the 4 colours used.
        dst = OUT / f"{name}.gif"
        out_frames[0].save(dst, save_all=True, append_images=out_frames[1:], duration=durations,
                           loop=0, disposal=1, optimize=False)
        Image.fromarray(np.array(out_frames[0].convert("RGB"))).save(OUT / f"{name}_f0.png")
        print(name, dst.stat().st_size)


if __name__ == "__main__":
    main()
