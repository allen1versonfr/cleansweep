"""cleansweep core: find duplicate pics/vids across the subfolders of one folder.

Rules:
  - Two copies in the same subfolder: keep one, remove the rest.
  - Copies in different subfolders: keep the one in the oldest subfolder.

Two kinds of match:
  - "exact": byte-for-byte identical files. Safe to merge automatically.
  - "similar": the same photo resized or re-saved (needs Pillow), or the same
    video re-encoded, resized, letterboxed or trimmed (needs OpenCV). Never merged
    automatically; the app shows them in review mode for a person to decide.
    Both checks are ported from PruneGuard's repost filter. Photos: two picture
    hashes and the shape must agree, then a block-by-block pixel comparison must
    too, so screenshots sharing a layout and memes on one template don't match.
    Videos: see videomatch.py.

Removed copies go to the Windows Recycle Bin, so any of them can be restored. On a
drive without one (a USB stick, a network drive) they're moved into <root>/_duplicates/
instead, keeping their relative path, because Windows would otherwise delete them for good.
"""

import datetime
import hashlib
import math
import os
import shutil
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import cache as cachelib
import cropmatch
import recycle
import videomatch

try:
    from PIL import Image, ImageChops, ImageFilter
    Image.MAX_IMAGE_PIXELS = None  # big panoramas are fine; this is the user's own folder
except ImportError:
    Image = None

try:  # iPhone HEIC photos
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff",
              ".raw", ".cr2", ".nef", ".arw", ".dng"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v", ".3gp", ".webm", ".mts", ".m2ts"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS
MP4_LIKE = {".mp4", ".mov", ".m4v", ".3gp"}
TRASH_NAME = "_duplicates"
CHUNK = 1024 * 1024

# Look-alike thresholds, from PruneGuard (tuned there on ~600 distinct images, ~1,000 re-saved/resized copies and
# ~400 different shots of the same scene).
NEAR_PH_MAX = 10      # 64-bit DCT hash: at most this many bits apart
NEAR_DH_MAX = 40      # 256-bit gradient hash: at most this many bits apart
NEAR_ASPECT = 0.03    # width/height within 3%
PIXEL_SIZE, PIXEL_GRID, PIXEL_MAX = 192, 24, 6
_DCT = [[math.cos(math.pi * (2 * x + 1) * u / 64) for x in range(32)] for u in range(8)]
# 64 bits cut into 11 chunks: two hashes at most 10 bits apart must agree exactly on at least one chunk.
_CHUNKS = [(i * 6, 6) for i in range(9)] + [(54, 5), (59, 5)]


# ---------------------------------------------------------------- metadata

@dataclass
class Meta:
    size: int
    mtime: float
    kind: str                      # "image", "video" or "other"
    taken: float | None = None     # when the photo/video was shot, from EXIF or the MP4 header
    camera: str | None = None
    width: int | None = None
    height: int | None = None
    duration: float | None = None  # seconds, videos only
    orientation: int = 1          # EXIF orientation tag
    picture_pixels: int | None = None  # videos: pixels inside any black bars, once the video has been fingerprinted
    shown: int | None = None           # a crop: pixels of the original's picture it still shows

    @property
    def pixels(self) -> int:
        """How much picture there is: black bars and frames don't count, and a crop counts only the part of the
        original it shows, even if it was enlarged afterwards."""
        own = self.picture_pixels or (self.width or 0) * (self.height or 0)
        return min(own, self.shown) if self.shown is not None else own

    @property
    def content_date(self) -> float:
        """Best guess at when this was made: date taken if known, else the file's modified time."""
        return self.taken if self.taken else self.mtime


def _exif_date(s) -> float | None:
    try:
        return datetime.datetime.strptime(str(s).strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _image_meta(path: Path, m: Meta) -> None:
    if Image is None:
        return
    with Image.open(path) as img:  # reads the header only
        m.width, m.height = img.size
        exif = img.getexif()
    if not exif:
        return
    m.orientation = exif.get(274, 1) or 1
    if m.orientation in (5, 6, 7, 8):
        m.width, m.height = m.height, m.width
    sub = exif.get_ifd(0x8769)  # Exif sub-IFD holds DateTimeOriginal
    m.taken = _exif_date(sub.get(36867) or sub.get(36868) or exif.get(306))
    make, model = str(exif.get(271, "")).strip("\x00 "), str(exif.get(272, "")).strip("\x00 ")
    if model.lower().startswith(make.lower()):
        make = ""
    m.camera = " ".join(x for x in (make, model) if x) or None


def _mp4_boxes(f, start: int, end: int):
    """Yield (type, payload start, payload end) for each ISO-BMFF box in [start, end)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield kind.decode("latin-1"), pos + hdr, min(pos + size, end)
        pos += size


def _video_meta(path: Path, m: Meta) -> None:
    """Creation date, duration and size from an MP4/MOV header, without any extra library."""
    if path.suffix.lower() not in MP4_LIKE:
        return
    with open(path, "rb") as f:
        for kind, s, e in _mp4_boxes(f, 0, m.size):
            if kind != "moov":
                continue
            for k2, s2, e2 in _mp4_boxes(f, s, e):
                if k2 == "mvhd":
                    f.seek(s2)
                    ver = f.read(4)[0]
                    if ver == 1:
                        created, _, scale, dur = struct.unpack(">QQIQ", f.read(28))
                    else:
                        created, _, scale, dur = struct.unpack(">IIII", f.read(16))
                    if created > 2082844800:  # seconds since 1904; 0 means "not set"
                        m.taken = created - 2082844800
                    if scale:
                        m.duration = dur / scale
                elif k2 == "trak" and not m.width:
                    for k3, s3, e3 in _mp4_boxes(f, s2, e2):
                        if k3 == "tkhd" and e3 - s3 >= 84:
                            f.seek(e3 - 8)
                            w, h = struct.unpack(">II", f.read(8))
                            if w >> 16 and h >> 16:
                                m.width, m.height = w >> 16, h >> 16
            return


def read_meta(path: Path) -> Meta:
    st = path.stat()
    ext = path.suffix.lower()
    kind = "image" if ext in IMAGE_EXTS else "video" if ext in VIDEO_EXTS else "other"
    m = Meta(size=st.st_size, mtime=st.st_mtime, kind=kind)
    try:
        if kind == "image":
            _image_meta(path, m)
        elif kind == "video":
            _video_meta(path, m)
    except Exception:
        pass  # unreadable or unusual header: size and dates from the file system are still there
    return m


# ---------------------------------------------------------------- remembered between scans (cache.py)
# Each kind of value carries a version: changing how it's computed means bumping it, so old entries are ignored.

def cached_meta(path: Path, cache) -> Meta:
    if cache is not None:
        raw = cache.get(path, "meta1")
        if raw is not None:
            try:
                return Meta(**cachelib.from_json(raw))
            except (TypeError, ValueError):
                pass
    m = read_meta(path)
    if cache is not None:
        cache.put(path, "meta1", cachelib.to_json({k: v for k, v in m.__dict__.items()
                                                   if k not in ("picture_pixels", "shown")}))
    return m


def cached_hash(path: Path, limit: int | None, cache) -> str:
    kind = f"sha{limit or 'all'}"
    if cache is not None:
        raw = cache.get(path, kind)
        if raw is not None:
            return raw.decode()
    h = file_hash(path, limit)
    if cache is not None:
        cache.put(path, kind, h.encode())
    return h


def cached_features(path: Path, m: Meta, cache):
    """image_features, remembered (blank and unreadable pictures too). Also restores the frame-trimmed size."""
    if cache is not None:
        raw = cache.get(path, "feat3")
        if raw is not None:
            try:
                got = cachelib.from_json(raw)
                if got["pp"]:
                    m.picture_pixels = got["pp"]
                return {(None if t < 0 else t): tuple(v) for t, *v in got["f"]} if got["f"] is not None else None
            except (KeyError, TypeError, ValueError):
                pass
    f = image_features(path, m)
    if cache is not None:
        cache.put(path, "feat3", cachelib.to_json({
            "f": None if f is None else [[-1 if t is None else t, *v] for t, v in f.items()],
            "pp": m.picture_pixels}))
    return f


def cached_orb(path: Path, m: Meta, cache):
    """The photo's ORB points for the crop search, remembered."""
    if cache is not None:
        raw = cache.get(path, "orb2")
        if raw is not None:
            try:
                a = cachelib.from_arrays(raw)
                return (a["pts"], a["des"], tuple(int(x) for x in a["size"])) if a else None
            except (KeyError, ValueError, OSError):
                pass
    try:
        f = cropmatch.features(_picture(path, cropmatch.SIDE, m.orientation, trim=False)[0])
    except Exception:
        f = None
    if cache is not None:
        cache.put(path, "orb2", cachelib.to_arrays() if f is None else
                  cachelib.to_arrays(pts=f[0], des=f[1], size=np.array(f[2])))
    return f


# ---------------------------------------------------------------- exact copies

def file_hash(path: Path, limit: int | None = None) -> str:
    """SHA-256 of the file, or of its first `limit` bytes."""
    h = hashlib.sha256()
    read = 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            read += len(chunk)
            if limit is not None and read >= limit:
                break
    return h.hexdigest()


def find_exact(files: list[Path], meta: dict[Path, Meta], progress=None, cache=None) -> list[list[Path]]:
    """Sets of byte-identical files. Size, then first 64 KB, then the full hash."""
    by_size = defaultdict(list)
    for p in files:
        if meta[p].size:
            by_size[meta[p].size].append(p)
    out = []
    candidates = [g for g in by_size.values() if len(g) > 1]
    for i, same_size in enumerate(candidates, 1):
        if progress:
            progress("Comparing identical files", i, len(candidates))
        by_head = defaultdict(list)
        for p in same_size:
            by_head[cached_hash(p, 64 * 1024, cache)].append(p)
        for same_head in by_head.values():
            if len(same_head) < 2:
                continue
            by_full = defaultdict(list)
            for p in same_head:
                by_full[cached_hash(p, None, cache)].append(p)
            out.extend(s for s in by_full.values() if len(s) > 1)
    return out


# ---------------------------------------------------------------- look-alike photos (from PruneGuard)

_TRANSPOSE = {2: [0], 3: [3], 4: [1], 5: [0, 2], 6: [4], 7: [0, 4], 8: [2]}  # EXIF orientation -> Image.Transpose ops
# The eight ways a copy can be turned or flipped (None = as is, else an Image.Transpose op). Checked so a photo
# rotated in an editor (pixels turned, no EXIF flag) or mirrored by a selfie camera still matches.
_TURNS = {None: set(), 0: {"mirrored"}, 2: {"rotated"}, 3: {"rotated"}, 4: {"rotated"},
          1: {"rotated", "mirrored"}, 5: {"rotated", "mirrored"}, 6: {"rotated", "mirrored"}}
_DCT_M = np.array(_DCT)
BORDER_TOL = 24       # a border row or column: every pixel within this of the corner colour
SAME_PIXELS = "same pixels, only the file info differs"
_PHOTO_ORDER = [SAME_PIXELS, "resized or re-saved", "cropped", "rotated", "mirrored", "borders added or cut",
                "colours, brightness or a small mark edited"]


def _trim(g):
    """Cut plain borders (black bars, white frames, padding) off a grayscale picture, judged from two corners.
    Returns the crop box, or None to leave it alone: when that would cut away more than 60% (a dark photo isn't
    a border) or only a hairline (JPEG noise)."""
    w, h = g.size
    box = (0, 0, w, h)
    for cx, cy in ((0, 0), (w - 1, h - 1)):
        x0, y0, x1, y1 = box
        bg = g.getpixel((min(max(cx, x0), x1 - 1), min(max(cy, y0), y1 - 1)))
        part = g.crop(box)
        mask = ImageChops.difference(part, Image.new("L", part.size, bg)).point(lambda v: 255 if v > BORDER_TOL else 0)
        bb = mask.getbbox()
        if bb:
            box = (x0 + bb[0], y0 + bb[1], x0 + bb[2], y0 + bb[3])
    if (box[2] - box[0]) * (box[3] - box[1]) < 0.4 * w * h:
        return None
    if box[0] <= w * .015 and box[1] <= h * .015 and box[2] >= w * .985 and box[3] >= h * .985:
        return None
    return box


def _picture(path: Path, side: int, orientation: int, mode: str = "L", trim: bool = True):
    """The picture upright, plain borders trimmed, at about `side` pixels (JPEGs decode at a fraction of full
    size). Returns (picture, share of the image left after trimming)."""
    with Image.open(path) as img:
        img.draft("RGB" if mode == "RGB" else "L", (side * 2, side * 2))
        g = img.convert(mode)
    for op in _TRANSPOSE.get(orientation, []):
        g = g.transpose(Image.Transpose(op))
    box = _trim(g if mode == "L" else g.convert("L")) if trim else None
    if not box:
        return g, 1.0
    return g.crop(box), (box[2] - box[0]) * (box[3] - box[1]) / (g.width * g.height)


def _gray(path: Path, side: int, orientation: int):
    return _picture(path, side, orientation)


def _bits(flags) -> int:
    return int("".join("1" if f else "0" for f in flags), 2)


def _hashes(g):
    """(64-bit DCT hash, 256-bit gradient hash, aspect ratio) of a prepared grayscale picture."""
    a = np.asarray(g.resize((32, 32), Image.LANCZOS), dtype=np.float64)
    co = (_DCT_M @ a @ _DCT_M.T).ravel()  # [v][u]: v from rows (y), u from columns (x)
    med = np.sort(co[1:])[31]
    d = np.asarray(g.resize((17, 16), Image.LANCZOS), dtype=np.int16)
    return _bits(co > med), _bits((d[:, :-1] > d[:, 1:]).ravel()), g.width / g.height


def image_features(path: Path, m: Meta):
    """{turn: (DCT hash, gradient hash, aspect)} for the picture as is and turned or flipped every way, or None
    if unreadable or nearly blank (blank or single-colour pictures would all look alike)."""
    if Image is None or not m.width or not m.height:
        return None
    try:
        g, kept = _gray(path, 128, m.orientation)
        if kept < 1:
            m.picture_pixels = int((m.width or 0) * (m.height or 0) * kept)  # a frame added isn't more picture
        if np.asarray(g.resize((32, 32), Image.LANCZOS), dtype=np.float64).std() < 6:
            return None
        return {t: _hashes(g if t is None else g.transpose(Image.Transpose(t))) for t in _TURNS}
    except Exception:
        return None


def looks_alike(f1, f2) -> bool:
    """Step 1: hashes and shape agree. Cheap, but screenshots and memes can pass it, so never enough alone."""
    (p1, d1, a1), (p2, d2, a2) = f1, f2
    if abs(a1 / a2 - 1) > NEAR_ASPECT:
        return False
    return (p1 ^ p2).bit_count() <= NEAR_PH_MAX and (d1 ^ d2).bit_count() <= NEAR_DH_MAX


def _block_diff(a, b) -> int:
    """The biggest difference in any small block. Each pixel only needs a match within one pixel of the same spot,
    so resizing and re-encoding barely register, while different text, faces or captions stand out."""
    def miss(x, y):
        return ImageChops.lighter(ImageChops.subtract(x, y.filter(ImageFilter.MaxFilter(3))),
                                  ImageChops.subtract(y.filter(ImageFilter.MinFilter(3)), x))
    diff = ImageChops.lighter(miss(a, b), miss(b, a))
    return max(diff.resize((PIXEL_GRID, PIXEL_GRID), Image.BOX).getdata())


EDIT_BAD_MAX = 3      # edited copies: blocks (of 576) allowed to disagree, for a small watermark or mark


def _blocks(x):
    """192x192 array -> 576 rows of the 64 pixels in each 8x8 block."""
    return x.reshape(24, 8, 24, 8).swapaxes(1, 2).reshape(576, 64)


def _corr(x, y) -> float:
    sx, sy = x.std(), y.std()
    if max(sx, sy) < 4:
        return 1.0   # plain in both
    if min(sx, sy) < 1.5:
        return -1.0  # detail in one, plain in the other
    return float(np.corrcoef(x, y)[0, 1])


def edited_blocks(a, b, where: bool = False):
    """How many 8x8 blocks of two 192x192 colour pictures don't share the same shapes. Brightness, contrast,
    saturation and black-and-white edits keep every block's shapes, so they score 0; a moved subject, a new
    caption or a different photo doesn't. A block agrees when its brightness pattern lines up, or when one colour
    channel does once pixels clipped to pure white or black by the edit (in only one copy) are left out."""
    A = np.asarray(a, dtype=np.float64)
    B = np.asarray(b, dtype=np.float64)
    lum = [_blocks(X @ [.299, .587, .114]) for X in (A, B)]
    chans = []
    for c in range(3):
        ca = (A[..., c] >= 245) | (A[..., c] <= 8)
        cb = (B[..., c] >= 245) | (B[..., c] <= 8)
        chans.append((_blocks(A[..., c]), _blocks(B[..., c]), _blocks(~(ca ^ cb))))
    bad = []
    for i in range(576):
        if _corr(lum[0][i], lum[1][i]) >= 0.6:
            continue
        if not any(v[i].sum() >= 16 and _corr(x[i][v[i]], y[i][v[i]]) >= 0.6 for x, y, v in chans):
            bad.append(i)
            if not where and len(bad) > EDIT_BAD_MAX:
                break
    return bad if where else len(bad)


MARK_MAX, MARK_EDGE, MARK_LONG, MARK_SHORT = 24, 5, 10, 6  # a watermark, in 8x8 blocks of a 24x24 grid


def watermark_only(bad: list[int]) -> bool:
    """Differences that look like a watermark or username added to one copy: one small patch (at most 10 blocks
    by 6, at most 24 blocks, about 4%) near an edge, where people put them, plus at most EDIT_BAD_MAX stray blocks
    elsewhere (re-encoding noise). Real ones measured 7 by 2 in a corner. A caption across the width, a sticker in
    the middle or a subject that moved doesn't fit."""
    if not bad or len(bad) > MARK_MAX + EDIT_BAD_MAX:
        return False
    g = PIXEL_SIZE // 8
    cells = {(i // g, i % g) for i in bad}
    # Only blocks in the band along the edges can be part of a watermark; anything further in is a stray.
    near_edge = {(r, c) for r, c in cells if min(r, c, g - 1 - r, g - 1 - c) < MARK_EDGE}
    for tall, wide in ((MARK_SHORT, MARK_LONG), (MARK_LONG, MARK_SHORT)):
        for r0 in range(g - tall + 1):
            for c0 in range(g - wide + 1):
                inside = sum(r0 <= r < r0 + tall and c0 <= c < c0 + wide for r, c in near_edge)
                if inside <= MARK_MAX and len(cells) - inside <= EDIT_BAD_MAX:
                    return True
    return False


def _inner(bad: list[int]) -> list[int]:
    """Bad blocks off the outermost ring: where two lined-up regions meet their crop edges, a pixel of difference
    in where each was cut shows up as a whole strip of mismatched blocks."""
    g = PIXEL_SIZE // 8
    return [i for i in bad if 0 < i // g < g - 1 and 0 < i % g < g - 1]


def _same_pixels(p1: Path, p2: Path) -> bool:
    with Image.open(p1) as a, Image.open(p2) as b:
        return a.size == b.size and a.convert("RGB").tobytes() == b.convert("RGB").tobytes()


EDITED = "colours, brightness or a small mark edited"
SAME_MOMENT_MAX = 30  # photos with one date taken, above which the small-crop search skips them


def _same_picture(a, b) -> tuple[int, bool] | None:
    """Two PIXEL_SIZE-square colour pictures: (block difference, edited?) when they show the same picture."""
    diff = _block_diff(a.convert("L"), b.convert("L"))
    if diff <= PIXEL_MAX:
        return diff, False
    bad = edited_blocks(a, b, where=True)
    if len(bad) <= EDIT_BAD_MAX or watermark_only(bad):
        return diff, True
    return None


CROP_EDIT_MAX = 16    # edited crops, after their colours are matched: real ones measured 1-14, wrong ones 27+
OVERLAP_MIN = 0.7     # copies that each cut a different area must still share this much of both pictures
STRONG_INLIERS = 150  # ORB points agreeing on one alignment: then only grain may differ (see compare_region)
GRAIN_BAD_MAX = 24    # blocks allowed to differ, compared blurred, for such strongly aligned copies
GRAIN_DIFF_MAX = 24   # and the most any block's brightness may change (grain edits 10 at most, a sticker 65)


def _colours_like(src, ref):
    """`src` with each colour channel remapped so its values are distributed like `ref`'s."""
    s, r = np.asarray(src), np.asarray(ref)
    out = np.empty_like(s)
    for c in range(3):
        v = s[..., c].ravel()
        target = np.sort(r[..., c].ravel())[np.linspace(0, r[..., c].size - 1, v.size).astype(int)]
        ch = np.empty_like(v)
        ch[np.argsort(v, kind="stable")] = target
        out[..., c] = ch.reshape(s.shape[:2])
    return Image.fromarray(out)


def _grain_only(a, b) -> bool:
    """Two lined-up PIXEL_SIZE-square pictures that differ only in grain (denoised or sharpened): compared slightly
    blurred, few blocks disagree in shape, and none changed much in brightness once colours are matched. Grain edits
    measured at most 10 levels; a sticker over the photo 65."""
    soft = lambda im: im.filter(ImageFilter.GaussianBlur(2))  # noqa: E731
    sa, sb = soft(a), soft(b)
    if len(_inner(edited_blocks(sa, sb, where=True))) > GRAIN_BAD_MAX:
        return False
    d = np.abs(np.asarray(_colours_like(sa, sb).convert("L"), float) - np.asarray(sb.convert("L"), float))
    g = PIXEL_SIZE // 8
    per_block = _blocks(d).mean(1).reshape(g, g)[1:-1, 1:-1]
    return float(per_block.max()) <= GRAIN_DIFF_MAX


def compare_crop(small: Path, ms: Meta, big: Path, mb: Meta, box) -> tuple[int, set[str]] | None:
    """Is `small` the part of `big` inside `box` (0-1 coordinates of big, untrimmed: a crop can cut a frame)?"""
    r = compare_region(small, ms, (0.0, 0.0, 1.0, 1.0), big, mb, box)
    return (r[0], r[1] | {"cropped"}) if r else None


def _side_for(box) -> int:
    """How big to load a photo so the region `box` still has about twice PIXEL_SIZE pixels of detail."""
    return min(6000, round(PIXEL_SIZE * 2 / max(0.01, min(box[2] - box[0], box[3] - box[1]))))


def compare_region(pa: Path, ma: Meta, box_a, pb: Path, mb: Meta, box_b, strong: bool = False) -> tuple[int, set[str]] | None:
    """Do the region `box_a` of photo a and `box_b` of photo b (0-1 coordinates, untrimmed) show the same picture?
    The regions come from lining the photos up, so this covers crops (box_a the whole of a) and copies that each
    cut a slightly different area. Before comparing, b's region is re-fitted to a's to the pixel."""
    try:
        a, _ = _picture(pa, _side_for(box_a), ma.orientation, "RGB", trim=False)  # a crop's edge isn't a frame
        w, h = a.size
        a = a.crop((round(box_a[0] * w), round(box_a[1] * h), round(box_a[2] * w), round(box_a[3] * h)))
        b, _ = _picture(pb, _side_for(box_b), mb.orientation, "RGB", trim=False)
        box, fit = cropmatch.refine(a.convert("L"), b.convert("L"), box_b)
        w, h = b.size
        b = b.crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
        # A small crop has little detail of its own: compare at half its size at most, so grain and JPEG noise
        # (which a big photo averages away when shrunk) don't count.
        n = max(48, min(PIXEL_SIZE, min(a.size + b.size) // 2))
        a = a.resize((n, n), Image.BOX).resize((PIXEL_SIZE, PIXEL_SIZE), Image.BILINEAR)
        b = b.resize((n, n), Image.BOX).resize((PIXEL_SIZE, PIXEL_SIZE), Image.BILINEAR)
        diff = _block_diff(a.convert("L"), b.convert("L"))
        if diff <= PIXEL_MAX:
            return diff, set()
        # Brightness or colour edited. A crop with full detail gets the same shape check as whole photos; a small
        # one, blurred up to size, would pass that by chance, so it gets the region's colours and must then line up
        # nearly as closely as an unedited crop.
        if n == PIXEL_SIZE:
            bad = _inner(edited_blocks(a, b, where=True))
            if len(bad) <= EDIT_BAD_MAX or watermark_only(bad):
                return diff, {EDITED}
            # Hundreds of points already agree on how the two line up, so only the grain differs: a dark photo
            # denoised or sharpened in one copy. Compared slightly blurred, a real copy measured 18 blocks; burst
            # shots of the same scene 48.
            if strong and _grain_only(a, b):
                return diff, {EDITED}
        diff = _block_diff(_colours_like(a, b).convert("L"), b.convert("L"))
        return (diff, {EDITED}) if diff <= CROP_EDIT_MAX else None
    except Exception:
        return None


def compare_photos(p1: Path, m1: Meta, p2: Path, m2: Meta, turn=None) -> tuple[int, set[str]] | None:
    """Step 2: shrink both to the same size (p1 turned by `turn`) and compare block by block, as they are and, if
    that fails, with brightness evened out. Returns (difference, how the copies differ), or None if they aren't
    the same picture or one can't be read."""
    try:
        a, kept1 = _picture(p1, PIXEL_SIZE, m1.orientation, "RGB")
        b, kept2 = _picture(p2, PIXEL_SIZE, m2.orientation, "RGB")
        if turn is not None:
            a = a.transpose(Image.Transpose(turn))
        a = a.resize((PIXEL_SIZE, PIXEL_SIZE), Image.BOX)
        b = b.resize((PIXEL_SIZE, PIXEL_SIZE), Image.BOX)
        how = set(_TURNS[turn])
        same = _same_picture(a, b)
        if same is None:
            return None
        diff, edited = same
        if edited:
            how.add(EDITED)
        if (kept1 < 1) != (kept2 < 1) or abs(kept1 - kept2) > .03:
            how.add("borders added or cut")
        if (m1.width or 0) * (m1.height or 0) != (m2.width or 0) * (m2.height or 0):
            how.add("resized or re-saved")
        if not how:
            how.add(SAME_PIXELS if _same_pixels(p1, p2) else "resized or re-saved")
        return diff, how
    except Exception:
        return None


def pixel_difference(p1: Path, m1: Meta, p2: Path, m2: Meta) -> int | None:
    """The block difference of two photos as they are, or None if they aren't the same picture."""
    r = compare_photos(p1, m1, p2, m2)
    return r[0] if r else None


def photo_label(how: set[str]) -> str:
    if len(how) > 1:
        how = how - {SAME_PIXELS}
    return ", ".join(x for x in _PHOTO_ORDER if x in how) or "resized or re-saved"


def find_similar(images: list[Path], meta: dict[Path, Meta], progress=None,
                 cache=None) -> list[tuple[list[Path], int, str]]:
    """Groups of look-alike photos, each with the worst pixel difference found inside it and how they differ."""
    feats = {}
    for i, p in enumerate(images, 1):
        if progress and (i % 20 == 0 or i == len(images)):
            progress("Fingerprinting photos", i, len(images))
        f = cached_features(p, meta[p], cache)
        if f:
            feats[p] = f

    # Every photo is indexed as is; each is then looked up turned every way, so a turned copy finds its original.
    buckets = defaultdict(list)
    for p, f in feats.items():
        for idx, (shift, bits) in enumerate(_CHUNKS):
            buckets[(idx, (f[None][0] >> shift) & ((1 << bits) - 1))].append(p)
    pairs: dict[tuple[Path, Path], object] = {}  # (a, b) -> how to turn a to match b; "as is" wins
    for a, f in feats.items():
        for turn, fa in f.items():
            seen = set()
            for idx, (shift, bits) in enumerate(_CHUNKS):
                for b in buckets.get((idx, (fa[0] >> shift) & ((1 << bits) - 1)), ()):
                    if b == a or b in seen:
                        continue
                    seen.add(b)
                    if not looks_alike(fa, feats[b][None]):
                        continue
                    if turn is None:
                        key = (a, b) if str(a) < str(b) else (b, a)
                        pairs[key] = None
                    elif (b, a) not in pairs and (a, b) not in pairs:
                        pairs[(a, b)] = turn

    parent = {p: p for p in feats}
    worst: dict[Path, int] = {}
    hows: dict[Path, set[str]] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, ((a, b), turn) in enumerate(sorted(pairs.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))), 1):
        if progress:
            progress("Checking look-alike photos", i, len(pairs))
        r = compare_photos(a, meta[a], b, meta[b], turn)
        if r is None:
            continue
        ra, rb = find(a), find(b)
        w = max(worst.get(ra, 0), worst.get(rb, 0), r[0])
        h = hows.get(ra, set()) | hows.get(rb, set()) | r[1]
        if ra != rb:
            parent[ra] = rb
            worst.pop(ra, None)
            hows.pop(ra, None)
        worst[rb], hows[rb] = w, h

    def join(a, b, r):
        ra, rb = find(a), find(b)
        w = max(worst.get(ra, 0), worst.get(rb, 0), r[0])
        h = hows.get(ra, set()) | hows.get(rb, set()) | r[1]
        if ra != rb:
            parent[ra] = rb
            worst.pop(ra, None)
            hows.pop(ra, None)
        worst[rb], hows[rb] = w, h

    # Crops: one picture cut out of another never matches as a whole, so line photos up by their ORB points.
    if cropmatch.available():
        orb = {}
        for i, p in enumerate(feats, 1):
            if progress and (i % 20 == 0 or i == len(feats)):
                progress("Looking for cropped photos", i, len(feats))
            f = cached_orb(p, meta[p], cache)
            if f:
                orb[p] = f
        # Photos taken at the same moment (date taken within 2 s) also get the slower template search, which finds
        # crops of any size. Gallery apps and editors keep the date taken when they crop.
        timed = sorted((meta[p].taken, str(p), p) for p in feats if meta[p].taken)
        same_time = set()
        for i, (t, _, p) in enumerate(timed):
            near = [q for t2, _, q in timed[i + 1:i + 1 + SAME_MOMENT_MAX] if t2 - t <= 2]
            if len(near) < SAME_MOMENT_MAX:  # dozens at one moment is a bulk import that reset dates, not a shoot
                same_time.update((p, q) if str(p) < str(q) else (q, p) for q in near)
        cands = {(a, b) if str(a) < str(b) else (b, a) for a, b in cropmatch.candidates(orb)} | same_time
        cands = sorted((c for c in cands if find(c[0]) != find(c[1])), key=lambda c: (str(c[0]), str(c[1])))
        for i, (a, b) in enumerate(cands, 1):
            if progress:
                progress("Checking cropped photos", i, len(cands))
            if find(a) == find(b):
                continue
            lined = cropmatch.align(orb[a], orb[b]) if a in orb and b in orb else None
            ov = cropmatch.overlap(lined[0], orb[a][2], orb[b][2]) if lined else None
            if ov:
                box_a, box_b, share_a, share_b = ov
                inside_a, inside_b = share_a >= 0.97, share_b >= 0.97
                # Most of both pictures, or one inside the other: overlapping halves of a panorama share far less.
                if (inside_a or inside_b or min(share_a, share_b) >= OVERLAP_MIN) and min(share_a, share_b) >= cropmatch.CROP_MIN:
                    r = compare_region(a, meta[a], box_a, b, meta[b], box_b, strong=lined[1] >= STRONG_INLIERS)
                    if r:
                        # Same framing, lined up: resized or re-saved. Otherwise at least one copy was cut.
                        how = r[1] | ({"resized or re-saved"} if inside_a and inside_b else {"cropped"})
                        if inside_a != inside_b:  # one is a crop of the other: it only shows part of the picture
                            small, big, share = (a, b, share_b) if inside_a else (b, a, share_a)
                            meta[small].shown = min(meta[small].shown or 1 << 62, int(meta[big].pixels * share))
                        join(a, b, (r[0], how))
                        continue
            box = None
            if (a, b) in same_time:
                small, big = (a, b) if meta[a].pixels <= meta[b].pixels else (b, a)
                try:
                    box = cropmatch.place_by_template(_picture(small, 600, meta[small].orientation, trim=False)[0],
                                                      _picture(big, cropmatch.TEMPLATE_SIDE, meta[big].orientation, trim=False)[0])
                except Exception:
                    box = None
            else:
                box = None
            if not box:
                continue
            r = compare_crop(small, meta[small], big, meta[big], box)
            if r:
                share = (box[2] - box[0]) * (box[3] - box[1])
                meta[small].shown = min(meta[small].shown or 1 << 62, int(meta[big].pixels * share))
                join(small, big, r)

    groups = defaultdict(list)
    for p in feats:
        groups[find(p)].append(p)
    return [(g, worst.get(root, 0), photo_label(hows.get(root, set()))) for root, g in groups.items() if len(g) > 1]


# ---------------------------------------------------------------- folders, keepers, results

def wanted(p: Path, all_files: bool) -> bool:
    if ".cleansweep-tmp" in p.name:
        return False  # left by an interrupted date write (add_date_taken): never a photo of the user's
    return all_files or p.suffix.lower() in MEDIA_EXTS


def collect(root: Path, all_files: bool) -> dict[Path, list[Path]]:
    """Map each top-level subfolder to every media file inside it (any depth). Files directly in the main folder
    count as one more folder, the main folder itself, so they're compared too."""
    groups: dict[Path, list[Path]] = {}
    loose = sorted(p for p in root.iterdir() if p.is_file() and wanted(p, all_files))
    if loose:
        groups[root] = loose
    for sub in sorted(p for p in root.iterdir() if p.is_dir() and p.name != TRASH_NAME):
        files = []
        for dirpath, _, names in os.walk(sub):
            for n in names:
                p = Path(dirpath) / n
                if wanted(p, all_files):
                    files.append(p)
        groups[sub] = files
    return groups


def folder_name(root: Path, folder: Path) -> str:
    """How a folder is named on screen: the subfolder's name, or the main folder's name marked as such."""
    return f"{root.name} (main folder)" if folder == root else folder.name


def folder_age(folder: Path, files: list[Path], meta: dict[Path, Meta]) -> tuple[float, float]:
    """(date of the oldest photo or video inside, folder creation time). Smaller = older.

    Content dates come first because copying a folder to a new drive resets its creation time but not the
    dates inside. A backup holding the same oldest photo ties on the first value, so creation time breaks it."""
    st = folder.stat()
    created = getattr(st, "st_birthtime", st.st_ctime)
    oldest = min((meta[p].content_date for p in files), default=created)
    return (oldest, created)


@dataclass
class Group:
    kind: str                  # "exact" or "similar"
    members: list[list[Path]]  # each entry: one picture's identical copies, preferred copy first; members[0] is
                               # the suggested keeper
    pixel_diff: int = 0        # similar photo groups only: worst block difference (0-6)
    detail: str = ""           # similar video groups only: how the copies differ
    note: str = ""

    def files(self) -> list[Path]:
        """One existing file per member (another identical copy if the first was already moved)."""
        out = []
        for copies in self.members:
            alive = next((p for p in copies if p.exists()), None)
            if alive:
                out.append(alive)
        return out


@dataclass
class ScanResult:
    root: Path
    owner: dict[Path, Path]
    ages: dict[Path, tuple[float, float]]
    meta: dict[Path, Meta]
    groups: list[Group] = field(default_factory=list)

    def suggested(self, files: list[Path], kind: str) -> Path:
        return pick_keeper(files, kind, self.owner, self.ages, self.meta, self.root)


def pick_keeper(files, kind, owner, ages, meta, root: Path | None = None) -> Path:
    """Exact copies: a copy in a subfolder over one loose in the main folder (the main folder is usually where
    unsorted files land), then the oldest subfolder, then oldest file, then shortest path.
    Look-alikes: the sharpest copy (most pixels) wins first, then the longest (an untrimmed video), then one
    that kept its date taken, then the exact-copy rule. A resized copy in an older folder isn't worth keeping
    over the full-size original."""
    base = lambda p: (owner[p] == root, ages[owner[p]], meta[p].mtime, len(str(p)), str(p))  # noqa: E731
    if kind == "similar":
        return min(files, key=lambda p: (-meta[p].pixels, -round(meta[p].duration or 0), meta[p].taken is None,
                                          *base(p)))
    return min(files, key=base)


# ---------------------------------------------------------------- keeping the best dates on a merge

def _when(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def plan_dates(keep: Path, others: list[Path], meta: dict[Path, Meta]) -> dict:
    """What a merge should carry over to the kept copy so no date is lost with the copies that move:
    the earliest modified date of all copies, and a date taken from another copy if the kept one has none.
    {"mtime": new modified time or None, "taken": date taken to add or None, "taken_from": that copy}."""
    copies = [p for p in [keep, *others] if p in meta]
    plan = {"mtime": None, "taken": None, "taken_from": None}
    if meta[keep].taken is None:
        donors = [p for p in others if meta.get(p) and meta[p].taken]
        if donors:
            donor = min(donors, key=lambda p: meta[p].taken)
            plan["taken"], plan["taken_from"] = meta[donor].taken, donor
    earliest = min([meta[p].mtime for p in copies] + ([plan["taken"]] if plan["taken"] else []))
    if earliest < meta[keep].mtime - 1:
        plan["mtime"] = earliest
    return plan


def add_date_taken(path: Path, ts: float) -> bool:
    """Write a date taken into a JPEG that has no EXIF block at all (typical of copies sent through chat apps),
    without re-encoding it: a small EXIF segment is inserted and the picture data is left byte for byte as it was.
    Checked on a temporary copy before it replaces the file. False if not possible (not a JPEG, already has EXIF,
    or the check failed); the file is then unchanged."""
    if Image is None or path.suffix.lower() not in (".jpg", ".jpeg"):
        return False
    data = path.read_bytes()
    if not data.startswith(b"\xff\xd8"):
        return False
    pos, insert_at = 2, 2
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xDA:  # start of the picture data: no more header segments
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        length = int.from_bytes(data[pos + 2:pos + 4], "big")
        if marker == 0xE1 and data[pos + 4:pos + 10] == b"Exif\x00\x00":
            return False  # has EXIF already: leave it alone rather than rewrite camera data
        if marker == 0xE0:
            insert_at = pos + 2 + length  # after the JFIF header, where EXIF belongs
        pos += 2 + length
    stamp = datetime.datetime.fromtimestamp(ts).strftime("%Y:%m:%d %H:%M:%S")
    exif = Image.Exif()
    exif[306] = stamp
    sub = exif.get_ifd(0x8769)
    sub[36867] = sub[36868] = stamp
    payload = exif.tobytes()
    if not payload.startswith(b"Exif\x00\x00"):
        payload = b"Exif\x00\x00" + payload
    if len(payload) + 2 > 0xFFFF:
        return False
    segment = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    tmp = path.with_name(f"{path.stem}.cleansweep-tmp{path.suffix}")  # keeps .jpg, so it reads as a photo
    try:
        tmp.write_bytes(data[:insert_at] + segment + data[insert_at:])
        with Image.open(tmp) as img:
            img.load()
        if abs((read_meta(tmp).taken or 0) - datetime.datetime.strptime(stamp, "%Y:%m:%d %H:%M:%S").timestamp()) > 1:
            raise ValueError("date didn't read back")
        os.replace(tmp, path)
        return True
    except Exception:
        tmp.unlink(missing_ok=True)
        return False


def apply_dates(keep: Path, plan: dict, meta: Meta) -> dict:
    """Carry out plan_dates on the kept file. Returns what happened: {"taken": written?, "mtime": set?}."""
    done = {"taken": False, "mtime": False}
    if plan["taken"]:
        done["taken"] = add_date_taken(keep, plan["taken"])
        if done["taken"]:
            meta.taken = plan["taken"]
    if plan["mtime"] is not None or done["taken"]:
        when = plan["mtime"] if plan["mtime"] is not None else meta.mtime
        st = keep.stat()
        os.utime(keep, (st.st_atime, when))
        meta.mtime, meta.size = when, keep.stat().st_size
        done["mtime"] = plan["mtime"] is not None
    return done


def remove_copy(root: Path, path: Path) -> str:
    """Remove one duplicate: to the Recycle Bin ("recycled"), or, on a drive without one, into
    <root>/_duplicates ("moved"). Never deleted outright."""
    if recycle.can_recycle(path) and recycle.send(path):
        return "recycled"
    move_to_trash(root, path)
    return "moved"


def move_to_trash(root: Path, path: Path) -> None:
    """Move one duplicate into <root>/_duplicates, keeping its relative path."""
    dest = root / TRASH_NAME / path.relative_to(root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(dest))


def scan(root: Path, all_files: bool = False, similar: bool = True, progress=None, cache=None) -> ScanResult:
    """Read metadata, find exact copies, then look-alike photos (with Pillow) and videos (with OpenCV).
    `progress(stage, done, total)` is called throughout. With a `cache` (cache.Cache), files unchanged since an
    earlier scan aren't read again."""
    groups = collect(root, all_files)
    owner = {f: sub for sub, files in groups.items() for f in files}
    files = list(owner)
    meta = {}
    for i, p in enumerate(files, 1):
        if progress and (i % 50 == 0 or i == len(files)):
            progress("Reading metadata", i, len(files))
        meta[p] = cached_meta(p, cache)
    ages = {sub: folder_age(sub, fs, meta) for sub, fs in groups.items()}
    res = ScanResult(root, owner, ages, meta)

    exact_of: dict[Path, list[Path]] = {}  # every file -> its identical copies, preferred first
    for s in find_exact(files, meta, progress, cache):
        keep = res.suggested(s, "exact")
        ordered = [keep] + [p for p in s if p != keep]
        res.groups.append(Group("exact", [[p] for p in ordered]))
        for p in s:
            exact_of[p] = ordered

    def add_similar(g: list[Path], **extra):
        keep = res.suggested(g, "similar")
        ordered = [keep] + [p for p in g if p != keep]
        res.groups.append(Group("similar", [exact_of.get(p, [p]) for p in ordered], **extra))

    # One file per distinct picture or video: identical copies are already handled above.
    distinct = [p for p in files if exact_of.get(p, [p])[0] == p]
    if similar and Image is not None:
        for g, diff, how in find_similar([p for p in distinct if meta[p].kind == "image"], meta, progress, cache):
            for p in g:
                for copy in exact_of.get(p, [p]):
                    meta[copy].shown = meta[p].shown
            add_similar(g, pixel_diff=diff, detail=how)
    if similar and videomatch.available():
        groups_v, picture, crops = videomatch.find_same_videos([p for p in distinct if meta[p].kind == "video"],
                                                               progress, cache)
        for p, px in picture.items():
            for copy in exact_of.get(p, [p]):
                meta[copy].picture_pixels = px
        for small, (big, share) in crops.items():
            for copy in exact_of.get(small, [small]):
                meta[copy].shown = int(meta[big].pixels * share)
        for g, detail in groups_v:
            add_similar(g, detail=detail)

    for g in res.groups:
        g.note = describe(g, res)
    if cache is not None:
        cache.forget_missing(root, set(files))
    return res


def describe(g: Group, res: ScanResult, files: list[Path] | None = None) -> str:
    files = files or [m[0] for m in g.members]
    folders = sorted({res.owner[p] for p in files}, key=lambda s: res.ages[s])
    names = [folder_name(res.root, f) for f in folders]
    word = "folders" if res.root in folders else "subfolders"  # the main folder isn't a subfolder
    if len(names) == 1:
        where = "the main folder" if folders[0] == res.root else f"the same subfolder, {names[0]}"
    else:
        where = f"{len(names)} {word}: " + ", ".join(names[:-1]) + " and " + names[-1]
    if g.kind == "exact":
        return f"{len(files)} identical copies in {where}"
    if res.meta[files[0]].kind == "video":
        return f"{len(files)} videos in {where}: {g.detail}. Check before merging."
    return f"{len(files)} look-alike photos in {where}: {g.detail or 'resized or re-saved'}. Check before merging."
