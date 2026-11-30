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

Nothing is deleted. Removed copies are moved into <root>/_duplicates/, keeping
their original relative path.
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

    @property
    def pixels(self) -> int:
        """How much picture there is: black bars added around a video copy don't count."""
        return self.picture_pixels or (self.width or 0) * (self.height or 0)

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


def find_exact(files: list[Path], meta: dict[Path, Meta], progress=None) -> list[list[Path]]:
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
            by_head[file_hash(p, 64 * 1024)].append(p)
        for same_head in by_head.values():
            if len(same_head) < 2:
                continue
            by_full = defaultdict(list)
            for p in same_head:
                by_full[file_hash(p)].append(p)
            out.extend(s for s in by_full.values() if len(s) > 1)
    return out


# ---------------------------------------------------------------- look-alike photos (from PruneGuard)

_TRANSPOSE = {2: [0], 3: [3], 4: [1], 5: [0, 2], 6: [4], 7: [0, 4], 8: [2]}  # EXIF orientation -> Image.Transpose ops


def _gray(path: Path, side: int, orientation: int):
    """The picture in grayscale, upright, at about `side` pixels. JPEGs decode at a fraction of full size."""
    with Image.open(path) as img:
        img.draft("L", (side * 2, side * 2))
        g = img.convert("L")
    for op in _TRANSPOSE.get(orientation, []):
        g = g.transpose(Image.Transpose(op))
    return g


def image_features(path: Path, m: Meta):
    """(64-bit DCT hash, 256-bit gradient hash, aspect ratio), or None if unreadable or nearly blank
    (blank or single-colour pictures would all look alike)."""
    if Image is None or not m.width or not m.height:
        return None
    try:
        g = _gray(path, 128, m.orientation)
        a = list(g.resize((32, 32), Image.LANCZOS).getdata())
        d = list(g.resize((17, 16), Image.LANCZOS).getdata())
    except Exception:
        return None
    mean = sum(a) / len(a)
    if (sum((v - mean) ** 2 for v in a) / len(a)) ** .5 < 6:
        return None
    rows = [a[k * 32:(k + 1) * 32] for k in range(32)]
    tmp = [[sum(_DCT[u][x] * rows[y][x] for x in range(32)) for u in range(8)] for y in range(32)]
    co = [sum(_DCT[v][y] * tmp[y][u] for y in range(32)) for v in range(8) for u in range(8)]
    med = sorted(co[1:])[31]
    ph = 0
    for c in co:
        ph = (ph << 1) | (c > med)
    dh = 0
    for r in range(16):
        for c in range(16):
            dh = (dh << 1) | (d[r * 17 + c] > d[r * 17 + c + 1])
    return ph, dh, m.width / m.height


def looks_alike(f1, f2) -> bool:
    """Step 1: hashes and shape agree. Cheap, but screenshots and memes can pass it, so never enough alone."""
    (p1, d1, a1), (p2, d2, a2) = f1, f2
    if abs(a1 / a2 - 1) > NEAR_ASPECT:
        return False
    return (p1 ^ p2).bit_count() <= NEAR_PH_MAX and (d1 ^ d2).bit_count() <= NEAR_DH_MAX


def pixel_difference(p1: Path, m1: Meta, p2: Path, m2: Meta) -> int | None:
    """Step 2: the biggest difference in any small block after shrinking both to the same size. Each pixel only
    needs a match within one pixel of the same spot, so resizing and re-encoding barely register, while different
    text, faces or captions stand out. None if either can't be read."""
    try:
        a = _gray(p1, PIXEL_SIZE, m1.orientation).resize((PIXEL_SIZE, PIXEL_SIZE), Image.BOX)
        b = _gray(p2, PIXEL_SIZE, m2.orientation).resize((PIXEL_SIZE, PIXEL_SIZE), Image.BOX)

        def miss(x, y):
            return ImageChops.lighter(ImageChops.subtract(x, y.filter(ImageFilter.MaxFilter(3))),
                                      ImageChops.subtract(y.filter(ImageFilter.MinFilter(3)), x))
        diff = ImageChops.lighter(miss(a, b), miss(b, a))
        return max(diff.resize((PIXEL_GRID, PIXEL_GRID), Image.BOX).getdata())
    except Exception:
        return None


def find_similar(images: list[Path], meta: dict[Path, Meta], progress=None) -> list[tuple[list[Path], int]]:
    """Groups of look-alike photos, each with the worst pixel difference found inside it."""
    feats = {}
    for i, p in enumerate(images, 1):
        if progress and (i % 20 == 0 or i == len(images)):
            progress("Fingerprinting photos", i, len(images))
        f = image_features(p, meta[p])
        if f:
            feats[p] = f

    buckets = defaultdict(list)
    for p, (ph, _, _) in feats.items():
        for idx, (shift, bits) in enumerate(_CHUNKS):
            buckets[(idx, (ph >> shift) & ((1 << bits) - 1))].append(p)
    pairs = set()
    for members in buckets.values():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                if a != b and looks_alike(feats[a], feats[b]):
                    pairs.add((a, b) if str(a) < str(b) else (b, a))

    parent = {p: p for p in feats}
    worst: dict[Path, int] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, (a, b) in enumerate(sorted(pairs, key=str), 1):
        if progress:
            progress("Checking look-alike photos", i, len(pairs))
        diff = pixel_difference(a, meta[a], b, meta[b])
        if diff is None or diff > PIXEL_MAX:
            continue
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
            worst[rb] = max(worst.get(ra, 0), worst.get(rb, 0), diff)
        else:
            worst[ra] = max(worst.get(ra, 0), diff)

    groups = defaultdict(list)
    for p in feats:
        groups[find(p)].append(p)
    return [(g, worst.get(root, 0)) for root, g in groups.items() if len(g) > 1]


# ---------------------------------------------------------------- folders, keepers, results

def collect(root: Path, all_files: bool) -> dict[Path, list[Path]]:
    """Map each top-level subfolder to every media file inside it (any depth)."""
    groups: dict[Path, list[Path]] = {}
    for sub in sorted(p for p in root.iterdir() if p.is_dir() and p.name != TRASH_NAME):
        files = []
        for dirpath, _, names in os.walk(sub):
            for n in names:
                p = Path(dirpath) / n
                if all_files or p.suffix.lower() in MEDIA_EXTS:
                    files.append(p)
        groups[sub] = files
    return groups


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
        return pick_keeper(files, kind, self.owner, self.ages, self.meta)


def pick_keeper(files, kind, owner, ages, meta) -> Path:
    """Exact copies: oldest subfolder, then oldest file, then shortest path.
    Look-alikes: the sharpest copy (most pixels) wins first, then the longest (an untrimmed video), then one
    that kept its date taken, then the exact-copy rule. A resized copy in an older folder isn't worth keeping
    over the full-size original."""
    base = lambda p: (ages[owner[p]], meta[p].mtime, len(str(p)), str(p))  # noqa: E731
    if kind == "similar":
        return min(files, key=lambda p: (-meta[p].pixels, -round(meta[p].duration or 0), meta[p].taken is None,
                                          *base(p)))
    return min(files, key=base)


def move_to_trash(root: Path, path: Path) -> None:
    """Move one duplicate into <root>/_duplicates, keeping its relative path."""
    dest = root / TRASH_NAME / path.relative_to(root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(dest))


def scan(root: Path, all_files: bool = False, similar: bool = True, progress=None) -> ScanResult:
    """Read metadata, find exact copies, then look-alike photos (with Pillow) and videos (with OpenCV).
    `progress(stage, done, total)` is called throughout."""
    groups = collect(root, all_files)
    owner = {f: sub for sub, files in groups.items() for f in files}
    files = list(owner)
    meta = {}
    for i, p in enumerate(files, 1):
        if progress and (i % 50 == 0 or i == len(files)):
            progress("Reading metadata", i, len(files))
        meta[p] = read_meta(p)
    ages = {sub: folder_age(sub, fs, meta) for sub, fs in groups.items()}
    res = ScanResult(root, owner, ages, meta)

    exact_of: dict[Path, list[Path]] = {}  # every file -> its identical copies, preferred first
    for s in find_exact(files, meta, progress):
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
        for g, diff in find_similar([p for p in distinct if meta[p].kind == "image"], meta, progress):
            add_similar(g, pixel_diff=diff)
    if similar and videomatch.available():
        groups_v, picture = videomatch.find_same_videos([p for p in distinct if meta[p].kind == "video"], progress)
        for p, px in picture.items():
            for copy in exact_of.get(p, [p]):
                meta[copy].picture_pixels = px
        for g, detail in groups_v:
            add_similar(g, detail=detail)

    for g in res.groups:
        g.note = describe(g, res)
    return res


def describe(g: Group, res: ScanResult, files: list[Path] | None = None) -> str:
    files = files or [m[0] for m in g.members]
    folders = {res.owner[p] for p in files}
    where = "different subfolders" if len(folders) > 1 else "the same subfolder"
    if g.kind == "exact":
        return f"{len(files)} identical copies in {where}"
    if res.meta[files[0]].kind == "video":
        return f"{len(files)} videos in {where}: {g.detail}. Check before merging."
    sizes = sorted({(res.meta[p].width, res.meta[p].height) for p in files}, reverse=True)
    extra = ""
    if len(sizes) > 1:
        extra = ", sizes " + " vs ".join(f"{w}x{h}" for w, h in sizes)
    return f"{len(files)} look-alike photos in {where} (resized or re-saved{extra}). Check before merging."
