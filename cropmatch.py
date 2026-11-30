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
CROP_MIN, CROP_MAX = 0.2, 0.92  # share of the bigger photo the crop covers; above that it's the whole picture


def available() -> bool:
    return cv2 is not None


def features(gray):
    """ORB points of a prepared grayscale picture (PIL image): (points scaled to SIDE, descriptors, size)."""
    a = np.asarray(gray)
    h, w = a.shape
    k = SIDE / max(h, w)
    if k < 1:
        a = cv2.resize(a, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
    orb = cv2.ORB_create(nfeatures=FEATURES, fastThreshold=10)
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
