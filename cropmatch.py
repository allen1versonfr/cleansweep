"""Cropped copies of a photo: one picture cut out of another, then maybe resized or re-saved.

The look-alike check in core.py compares whole pictures, so a crop never reaches it. Here each photo gets a few
hundred ORB points: small corners and edges that look the same however the picture is cut or scaled. Photos sharing
many of those points are lined up (where does one sit inside the other, at what scale?), and the matching region is
then compared block by block like any look-alike, so two photos of the same place taken a moment apart don't count.

Needs OpenCV and NumPy, like the video check.
"""

from collections import defaultdict
from itertools import combinations

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None

SIDE = 640            # photos are searched at about this size (long side)
FEATURES = 400        # ORB points per photo
LSH_TABLES, LSH_BITS = 6, 18  # candidate search: points agreeing on this many sampled bits, in any of these tables
GROUP_MAX = 40        # a key shared by more photos than this is a plain texture, not evidence
MIN_VOTES = 6         # shared keys before two photos are lined up
MIN_INLIERS = 25      # points that agree on one placement
MAX_TURN = 0.03       # radians: a crop isn't rotated
CROP_MIN, CROP_MAX = 0.01, 0.92  # share of the bigger photo the crop covers; above that it's the whole picture


def available() -> bool:
    return cv2 is not None


def features(gray, side: int = SIDE, n: int = FEATURES, small: int = 480):
    """ORB points of a prepared grayscale picture (PIL image), searched at about `side` pixels (long side), or
    enlarged to `small` if it's smaller than that: a tiny crop has too few corners at its own size. Returns
    (points, descriptors, searched size)."""
    a = np.asarray(gray)
    h, w = a.shape
    k = side / max(h, w) if max(h, w) > side else max(1.0, small / max(h, w))
    if k != 1:
        a = cv2.resize(a, (max(1, round(w * k)), max(1, round(h * k))),
                       interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    orb = cv2.ORB_create(nfeatures=n, fastThreshold=10)
    kps, des = orb.detectAndCompute(a, None)
    if des is None or len(kps) < MIN_INLIERS:
        return None
    pts = np.array([kp.pt for kp in kps], np.float32)
    return pts, des, (a.shape[1], a.shape[0])


def candidates(feats: dict) -> list[tuple]:
    """Pairs of photos sharing enough ORB points to be worth lining up."""
    ids = list(feats)
    if len(ids) < 2:
        return []
    owner = np.concatenate([np.full(len(feats[p][1]), i, np.int32) for i, p in enumerate(ids)])
    des = np.concatenate([feats[p][1] for p in ids])  # 32 bytes per point; bits are read straight from these
    rng = np.random.default_rng(7)
    votes: dict[tuple[int, int], int] = defaultdict(int)
    for _ in range(LSH_TABLES):
        keys = np.zeros(len(des), np.int64)
        for j, c in enumerate(rng.choice(des.shape[1] * 8, LSH_BITS, replace=False)):
            keys |= ((des[:, c // 8] >> (c % 8)) & 1).astype(np.int64) << j
        order = np.argsort(keys, kind="stable")
        ks, ow = keys[order], owner[order]
        cuts = np.flatnonzero(np.diff(ks)) + 1
        for grp in np.split(ow, cuts):
            if len(grp) < 2:
                continue
            u = np.unique(grp)
            if 1 < len(u) <= GROUP_MAX:
                for a, b in combinations(u.tolist(), 2):
                    votes[(a, b)] += 1
    return [(ids[a], ids[b]) for (a, b), v in votes.items() if v >= MIN_VOTES]


def align(fa, fb):
    """How photo a lines up on photo b by their shared ORB points: (2x3 transform from a's searched pixels to b's,
    points that agree), or None if they don't line up as a scaled, shifted, unrotated copy."""
    pa, da, _ = fa
    pb, db, _ = fb
    m = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [x[0] for x in m if len(x) == 2 and x[0].distance < 0.8 * x[1].distance]
    if len(good) < MIN_INLIERS:
        return None
    M, inl = cv2.estimateAffinePartial2D(pa[[g.queryIdx for g in good]], pb[[g.trainIdx for g in good]],
                                         method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if M is None or int(inl.sum()) < MIN_INLIERS:
        return None
    if abs(np.arctan2(M[1, 0], M[0, 0])) > MAX_TURN or np.hypot(M[0, 0], M[1, 0]) <= 0:
        return None
    return M, int(inl.sum())


def overlap(M, sa, sb):
    """The part of the picture both photos show, given align()'s transform: (box in a, box in b, share of a it
    covers, share of b it covers), boxes in 0-1 coordinates of each photo."""
    (aw, ah), (bw, bh) = sa, sb
    c = np.array([[0, 0, 1], [aw, ah, 1]], np.float64) @ M.T  # a's frame, in b's pixels
    x0, y0 = max(0.0, c[0][0]), max(0.0, c[0][1])
    x1, y1 = min(float(bw), c[1][0]), min(float(bh), c[1][1])
    if x1 <= x0 or y1 <= y0:
        return None
    inv = cv2.invertAffineTransform(M)
    d = np.array([[x0, y0, 1], [x1, y1, 1]], np.float64) @ inv.T  # the same region, in a's pixels
    box_b = (x0 / bw, y0 / bh, x1 / bw, y1 / bh)
    box_a = (max(0.0, d[0][0] / aw), max(0.0, d[0][1] / ah), min(1.0, d[1][0] / aw), min(1.0, d[1][1] / ah))
    share = lambda b: (b[2] - b[0]) * (b[3] - b[1])  # noqa: E731
    return box_a, box_b, share(box_a), share(box_b)


def place(fa, fb):
    """Where photo a sits inside photo b (or b inside a). Returns (small, big, box in big's 0-1 coordinates) with
    small/big as 0 for a and 1 for b, or None when one isn't a crop of the other."""
    pa, da, sa = fa
    pb, db, sb = fb
    m = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [x[0] for x in m if len(x) == 2 and x[0].distance < 0.8 * x[1].distance]
    if len(good) < MIN_INLIERS:
        return None
    src = pa[[g.queryIdx for g in good]]
    dst = pb[[g.trainIdx for g in good]]
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if M is None or int(inl.sum()) < MIN_INLIERS:
        return None
    scale = float(np.hypot(M[0, 0], M[1, 0]))
    if abs(np.arctan2(M[1, 0], M[0, 0])) > MAX_TURN or scale <= 0:
        return None
    for small, big, T, (sw, sh), (bw, bh) in ((0, 1, M, sa, sb), (1, 0, cv2.invertAffineTransform(M), sb, sa)):
        corners = np.array([[0, 0, 1], [sw, sh, 1]], np.float32) @ T.T
        x0, y0 = corners[0]
        x1, y1 = corners[1]
        inside = x0 >= -0.02 * bw and y0 >= -0.02 * bh and x1 <= 1.02 * bw and y1 <= 1.02 * bh
        share = (x1 - x0) * (y1 - y0) / (bw * bh)
        if inside and CROP_MIN <= share <= CROP_MAX:
            box = (max(0.0, x0 / bw), max(0.0, y0 / bh), min(1.0, x1 / bw), min(1.0, y1 / bh))
            return small, big, box
    return None


TEMPLATE_SIDE = 1000  # the bigger photo is searched at about this size
TEMPLATE_MIN = 0.85   # correlation needed where the crop fits


def _fit(b, s, fracs):
    """(score, width share, box) for template `s` shrunk to each width share in `fracs` and slid over `b`, best
    first, or None for a plain template."""
    bh, bw = b.shape
    sh, sw = s.shape
    out = []
    for frac in fracs:
        tw = round(bw * frac)
        th = round(tw * sh / sw)
        share = tw * th / (bw * bh)
        if th > bh or th < 10 or tw < 10 or not CROP_MIN <= share <= CROP_MAX:
            continue
        t = cv2.resize(s, (tw, th), interpolation=cv2.INTER_AREA)
        if t.std() < 8:
            return None  # a plain crop (sky, a wall) fits anywhere: not evidence
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(b, t, cv2.TM_CCOEFF_NORMED))
        out.append((score, frac, (x / bw, y / bh, (x + tw) / bw, (y + th) / bh)))
    return sorted(out, reverse=True)


def _shrink(a, side):
    k = side / max(a.shape)
    return cv2.resize(a, (round(a.shape[1] * k), round(a.shape[0] * k)), interpolation=cv2.INTER_AREA) if k < 1 else a


def place_by_template(small, big):
    """Slide `small` (PIL grayscale), shrunk to a range of sizes, over `big` and keep the best fit: for crops too
    small to line up by their points (under about a fifth of the photo). Too slow for every pair of photos, so the
    scanner only runs it on photos taken at the same moment. All sizes are tried on a small copy first, then the best two again at full
    size. Returns the box in big's 0-1 coordinates, or None."""
    big_a = np.asarray(big, np.float32)
    s = np.asarray(small, np.float32)
    rough = _fit(_shrink(big_a, TEMPLATE_SIDE // 2), s, np.geomspace(0.08, 0.96, 30))
    if not rough or rough[0][0] < TEMPLATE_MIN - 0.15:
        return None
    fine = _fit(_shrink(big_a, TEMPLATE_SIDE), s,
                sorted({f * k for _, f, _ in rough[:2] for k in (0.96, 0.98, 1.0, 1.02, 1.04)}))
    if not fine or fine[0][0] < TEMPLATE_MIN:
        return None
    return fine[0][2]


def refine(small, big, box):
    """Re-fit `small` around `box` in `big` (both PIL grayscale, big at the size it will be compared at), in steps
    of half a percent, so the pixel check lines up to the pixel. Returns the improved box (0-1 coordinates)."""
    b = np.asarray(big, np.float32)
    s = np.asarray(small, np.float32)
    bh, bw = b.shape
    sh, sw = s.shape
    x0, y0, x1, y1 = box[0] * bw, box[1] * bh, box[2] * bw, box[3] * bh
    m = int(0.06 * (x1 - x0)) + 6
    rx, ry = max(0, int(x0) - m), max(0, int(y0) - m)
    region = b[ry:min(bh, int(y1) + m), rx:min(bw, int(x1) + m)]
    best = (-2.0, box)
    for k in np.linspace(0.97, 1.03, 13):
        tw = round((x1 - x0) * k)
        th = round(tw * sh / sw)
        if tw < 10 or th < 10 or tw > region.shape[1] or th > region.shape[0]:
            continue
        t = cv2.resize(s, (tw, th), interpolation=cv2.INTER_AREA if tw < sw else cv2.INTER_CUBIC)
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(region, t, cv2.TM_CCOEFF_NORMED))
        if score > best[0]:
            best = (score, ((rx + x) / bw, (ry + y) / bh, (rx + x + tw) / bw, (ry + y + th) / bh))
    return best[1], best[0]
