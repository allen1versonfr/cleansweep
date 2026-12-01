"""Same video, re-encoded: ported from PruneGuard's repost filter.

Re-encoded, resized, letterboxed or trimmed copies of a video are different files, so the identical-file check misses
them. A video's fingerprint is a small grayscale thumbnail every half second (at most 32, spread over the video). Two
videos are the same when, lined up in time, nearly every frame matches in every part of the picture: a person moving,
a hand, a different shot all break it, so different videos filmed in the same place don't match. PruneGuard measured
this on 245 test videos (6,372 different pairs, including different takes in the same room): no false matches; every
re-encode, resize, letterbox, fade-in and frame-rate change caught, and nearly all trims.

Needs OpenCV (opencv-python-headless) and NumPy. Without them `available()` is False and nothing is matched.
"""

import ctypes
import struct
import sys
import zlib
from pathlib import Path

import cropmatch

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None

VSIG_FRAMES, VSIG_STEP, VSIG_SIDE, VSIG_BLOCK = 32, 0.5, 32, 4
VSIG_TIGHT = 0.6      # a frame matches when no 4x4 block of its 32x32 thumbnail differs more than this (z-scored)
VSIG_SKIP = 4         # blocks (of 64) allowed to differ per frame: watermarks, small stickers
VSIG_SHARE, VSIG_COVER, VSIG_MIN = 0.85, 0.5, 4  # share of lined-up frames that match, of the shorter video covered
KEY_BITS, MIN_VOTES = 12, 3  # candidate search: frame keys this close, in at least this many frames


def available() -> bool:
    return cv2 is not None


def _cv_path(path: Path) -> str:
    """OpenCV on Windows can't open paths with non-ASCII characters; the short 8.3 path is plain ASCII."""
    s = str(path)
    if sys.platform != "win32" or s.isascii():
        return s
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(s, buf, len(buf))
    return buf.value if 0 < n < len(buf) else s


def signature(path: Path, box=None, times=None) -> tuple[bytes, int, list] | None:
    """(the video's fingerprint, compressed; pixels of picture inside any black bars; ORB points of three frames,
    for finding cropped copies), or None if OpenCV can't read it. With `box` (0-1 coordinates of the frame), the
    fingerprint is of that region only, at the given frame `times` if any: used to check a cropped copy."""
    if cv2 is None:
        return None
    grabbed = []
    try:
        cap = cv2.VideoCapture(_cv_path(path))
        try:
            if not cap.isOpened():
                return None
            fps, n = cap.get(cv2.CAP_PROP_FPS) or 0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if fps <= 0 or n <= 0:
                return None
            dur = n / fps
            step = max(VSIG_STEP, dur / VSIG_FRAMES)
            for t in (times if times is not None else [step * (i + 0.5) for i in range(max(1, int(dur / step)))]):
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                ok, fr = cap.read()
                if ok and fr is not None:
                    grabbed.append((t, cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)))
        finally:
            cap.release()
    except Exception:
        return None
    if len(grabbed) < 2:
        return None
    if box is not None:
        h, w = grabbed[0][1].shape
        x0, y0, x1, y1 = round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)
        grabbed = [(t, g[y0:y1, x0:x1]) for t, g in grabbed if g.shape == (h, w)]
        out = [struct.pack("<fH", dur, len(grabbed))]
        for t, g in grabbed:
            out.append(struct.pack("<f", t) + cv2.resize(g, (VSIG_SIDE, VSIG_SIDE), interpolation=cv2.INTER_AREA).tobytes())
        return zlib.compress(b"".join(out)), int((y1 - y0) * (x1 - x0)), []
    points = []
    for k in (len(grabbed) // 4, len(grabbed) // 2, 3 * len(grabbed) // 4):
        try:
            f = cropmatch.features(grabbed[k][1])
        except Exception:
            f = None
        if f:
            points.append(f)
    acc = np.zeros_like(grabbed[0][1])
    for _, g in grabbed:
        if g.shape == acc.shape:
            acc = np.maximum(acc, g)
    rows, cols = np.where(acc.max(1) > 24)[0], np.where(acc.max(0) > 24)[0]  # black bars added around a copy
    y0, y1 = (rows[0], rows[-1] + 1) if len(rows) else (0, acc.shape[0])
    x0, x1 = (cols[0], cols[-1] + 1) if len(cols) else (0, acc.shape[1])
    out = [struct.pack("<fH", dur, len(grabbed))]
    for t, g in grabbed:
        g = g[y0:y1, x0:x1] if g.shape == acc.shape else g
        out.append(struct.pack("<f", t) + cv2.resize(g, (VSIG_SIDE, VSIG_SIDE), interpolation=cv2.INTER_AREA).tobytes())
    return zlib.compress(b"".join(out)), int((y1 - y0) * (x1 - x0)), points


def unpack(blob: bytes | None):
    """(duration, frame times, z-scored thumbnails, which frames have detail) or None."""
    if not blob or np is None:
        return None
    try:
        raw = zlib.decompress(blob)
        dur, n = struct.unpack_from("<fH", raw)
        S, sz = VSIG_SIDE, 4 + VSIG_SIDE * VSIG_SIDE
        if len(raw) != 6 + n * sz or n < 2:
            return None
        t = np.array([struct.unpack_from("<f", raw, 6 + i * sz)[0] for i in range(n)], np.float32)
        th = np.stack([np.frombuffer(raw, np.uint8, S * S, 6 + i * sz + 4) for i in range(n)]).astype(np.float32)
    except Exception:
        return None
    sd = th.std(1)
    z = ((th - th.mean(1, keepdims=True)) / np.maximum(sd, 1)[:, None]).reshape(n, S, S)
    return float(dur), t, z, sd >= 6  # nearly flat frames (black, fades) match anything: they don't count


def _turned(u, quarter: int, mirror: bool):
    """The fingerprint turned `quarter` quarter-turns and optionally mirrored. Thumbnails are square, so a copy
    saved sideways or upside down gives exactly these thumbnails."""
    z = np.rot90(u[2], quarter, axes=(1, 2))
    if mirror:
        z = z[:, :, ::-1]
    return u[0], u[1], np.ascontiguousarray(z), u[3]


TURNS = [(q, m) for m in (False, True) for q in range(4)]  # as is first


def _mirror(u):
    return _turned(u, 0, True)


def _align(a, b) -> dict | None:
    """Video a against video b, at the best time offset (handles trims)."""
    da, ta, za, fa = a
    db_, tb, zb, fb = b
    if fa.sum() < 3 or fb.sum() < 3:
        return None
    S, B = VSIG_SIDE, VSIG_BLOCK
    blk = np.abs(za[:, None] - zb[None, :]).reshape(len(ta), len(tb), S // B, B, S // B, B).mean((3, 5))
    blk = np.sort(blk.reshape(len(ta), len(tb), -1), 2)
    D = blk[:, :, -1 - VSIG_SKIP]  # the worst block (after the allowed ones)
    step_a = float(ta[1] - ta[0]) if len(ta) > 1 else max(da, VSIG_STEP)
    step_b = float(tb[1] - tb[0]) if len(tb) > 1 else max(db_, VSIG_STEP)
    g = min(step_a, step_b) / 2
    offs = np.arange(-da, db_ + g, g, dtype=np.float32)
    tt = ta[None, :] + offs[:, None]  # where each frame of a lands on b's timeline
    if len(tb) > 1:
        j = np.clip(np.searchsorted(tb, tt), 1, len(tb) - 1)
        j = np.where(np.abs(tb[j - 1] - tt) < np.abs(tb[j] - tt), j - 1, j)
    else:
        j = np.zeros(tt.shape, int)
    ok = (np.abs(tb[j] - tt) <= step_b * 0.6) & fa[None, :] & fb[j]
    d = D[np.arange(len(ta))[None, :], j]
    matched, overlap = ((d <= VSIG_TIGHT) & ok).sum(1), ok.sum(1)
    matched = np.where(overlap >= 3, matched, -1)
    k = int(np.argmax(matched))
    if matched[k] < 0:
        return None
    ov = int(overlap[k])
    return {"matched": int(matched[k]), "overlap": ov, "share": matched[k] / ov, "cover": ov / max(1, int(fa.sum())),
            "offset": float(offs[k]), "duration": (da, db_)}


def _static(u) -> bool:
    """A video that barely changes (a still picture with music, a fixed camera). Two of those can match without
    being the same video, so the app says to watch both before deciding."""
    _, _, z, f = u
    z = z[f]
    if len(z) < 3:
        return True
    S, B = VSIG_SIDE, VSIG_BLOCK
    blk = np.abs(z[1:] - z[:-1]).reshape(len(z) - 1, S // B, B, S // B, B).mean((2, 4)).reshape(len(z) - 1, -1)
    still = np.sort(blk, 1)[:, -1 - VSIG_SKIP] <= VSIG_TIGHT
    return float(still.mean()) >= 0.8


def match(a, b) -> dict | None:
    """How video a matches video b (both unpacked), also mirrored. Coverage is measured on the shorter video, so a
    trimmed copy matches its full-length original from either side. "ok" when they're the same video."""
    if a is None or b is None:
        return None
    if a[0] > b[0]:  # line up the shorter video against the longer one
        a, b = b, a
    best = None
    for q, m in TURNS:
        st = _align(_turned(a, q, m), b)
        if st and (best is None or st["share"] > best["share"] + 1e-9):
            best = dict(st, mirrored=m, rotated=q != 0)
    if best:
        best["ok"] = best["matched"] >= VSIG_MIN and best["share"] >= VSIG_SHARE and best["cover"] >= VSIG_COVER
        best["static"] = _static(a) and _static(b)
    return best


def flags(st: dict) -> set[str]:
    """How two matching videos differ, beyond being re-encoded."""
    da, db_ = st["duration"]
    out = set()
    if st.get("mirrored"):
        out.add("mirrored")
    if st.get("rotated"):
        out.add("rotated")
    if abs(da - db_) > max(0.5, 0.05 * max(da, db_)):
        out.add("trimmed")
    if st.get("static"):
        out.add("static")
    return out


def label(fl: set[str]) -> str:
    bits = [f for f in ("trimmed", "cropped", "rotated", "mirrored") if f in fl]
    text = "same video, re-encoded" + (f" (some copies {' and '.join(bits)})" if bits else "")
    if "static" in fl:
        text += "; it barely moves, so watch them before deciding"
    return text


def _frame_keys(z):
    """64-bit key per frame (8x8 block means above the median), to find candidate videos quickly."""
    n, S = len(z), VSIG_SIDE
    m = z.reshape(n, 8, S // 8, 8, S // 8).mean((2, 4)).reshape(n, 64)
    bits = (m > np.median(m, 1, keepdims=True)).astype(np.uint64)
    return (bits << np.arange(64, dtype=np.uint64)).sum(1, dtype=np.uint64)


def _popcount64(x):
    if hasattr(np, "bitwise_count"):
        return np.bitwise_count(x)
    return np.unpackbits(x.view(np.uint8).reshape(*x.shape, 8), axis=-1).sum(-1)


def cached_signature(path: Path, cache):
    """signature(path), remembered between scans (see cache.py). Unreadable videos are remembered too."""
    import cache as cachelib
    if cache is not None:
        raw = cache.get(path, "vsig2")
        if raw is not None:
            try:
                a = cachelib.from_arrays(raw)
                if not a:
                    return None
                pts = [(a[f"p{i}"], a[f"d{i}"], tuple(int(x) for x in a[f"s{i}"])) for i in range(int(a["n"]))]
                return a["blob"].tobytes(), int(a["px"]), pts
            except (KeyError, ValueError, OSError):
                pass
    sig = signature(path)
    if cache is not None:
        if sig is None:
            cache.put(path, "vsig2", cachelib.to_arrays())
        else:
            parts = {"blob": np.frombuffer(sig[0], np.uint8), "px": np.array(sig[1]), "n": np.array(len(sig[2]))}
            for i, (p, d, s) in enumerate(sig[2]):
                parts.update({f"p{i}": p, f"d{i}": d, f"s{i}": np.array(s)})
            cache.put(path, "vsig2", cachelib.to_arrays(**parts))
    return sig


def find_same_videos(videos: list[Path], progress=None, cache=None):
    """(groups of videos that are the same video re-encoded, each with a short description; picture pixels of every
    video read, not counting black bars; {cropped copy: (the video it was cut from, share of its frame)})."""
    crops: dict[Path, tuple[Path, float]] = {}
    if cv2 is None:
        return [], {}, crops
    sigs, picture, points = {}, {}, {}
    for i, p in enumerate(videos, 1):
        if progress:
            progress("Fingerprinting videos", i, len(videos))
        sig = cached_signature(p, cache)
        u = unpack(sig[0]) if sig else None
        if u is not None:
            sigs[p], picture[p] = u, sig[1]
            if sig[2]:
                points[p] = sig[2]
    paths = list(sigs)
    if len(paths) < 2:
        return [], picture, crops

    # Candidate search: each frame's 64-bit key; videos sharing several close keys get the full check.
    keys = [_frame_keys(sigs[p][2])[sigs[p][3]] for p in paths]
    K = np.concatenate(keys) if keys else np.zeros(0, np.uint64)
    own = np.concatenate([np.full(len(k), i) for i, k in enumerate(keys)]) if keys else np.zeros(0, int)

    parent = list(range(len(paths)))
    found: dict[int, set[str]] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, p in enumerate(paths):
        if progress:
            progress("Comparing videos", i + 1, len(paths))
        votes = np.zeros(len(paths), np.int32)
        for q, m in TURNS:
            u = _turned(sigs[p], q, m)
            for key in _frame_keys(u[2])[u[3]]:
                close = _popcount64(K ^ key) <= KEY_BITS
                if close.any():
                    votes[np.unique(own[close])] += 1
        for j in np.flatnonzero(votes >= MIN_VOTES):
            if j <= i or find(i) == find(int(j)):
                continue
            st = match(sigs[p], sigs[paths[j]])
            if st and st["ok"]:
                ri, rj = find(i), find(int(j))
                parent[ri] = rj
                found[rj] = found.pop(ri, set()) | found.get(rj, set()) | flags(st)

    # Cropped copies (a vertical cut for phones, a zoom): line up a frame of each by its ORB points, fingerprint the
    # bigger video again inside that region only, and the usual frame-by-frame check decides.
    index = {p: i for i, p in enumerate(paths)}
    pooled = {p: (None, np.concatenate([f[1] for f in fs]), None) for p, fs in points.items()}
    cands = [(a, b) for a, b in cropmatch.candidates(pooled) if find(index[a]) != find(index[b])]
    for n, (a, b) in enumerate(cands, 1):
        if progress:
            progress("Checking cropped videos", n, len(cands))
        if find(index[a]) == find(index[b]):
            continue
        placed = next((pl for fa in points[a] for fb in points[b] if (pl := cropmatch.place(fa, fb))), None)
        if not placed:
            continue
        small, big = (a, b) if placed[0] == 0 else (b, a)
        cut = signature(big, placed[2], [float(t) for t in sigs[big][1]])
        st = match(sigs[small], unpack(cut[0]) if cut else None)
        if st and st["ok"]:
            box = placed[2]
            crops[small] = (big, (box[2] - box[0]) * (box[3] - box[1]))
            ri, rj = find(index[small]), find(index[big])
            parent[ri] = rj
            found[rj] = found.pop(ri, set()) | found.get(rj, set()) | flags(st) | {"cropped"}

    groups: dict[int, list[Path]] = {}
    for i, p in enumerate(paths):
        groups.setdefault(find(i), []).append(p)
    return [(g, label(found.get(r, set()))) for r, g in groups.items() if len(g) > 1], picture, crops
