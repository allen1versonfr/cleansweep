"""Merges keep the earliest dates on the kept copy. Run: python tests/test_dates.py"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image  # noqa: E402

import core  # noqa: E402
from make_media import photo  # noqa: E402
from session import Session  # noqa: E402

failures = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def picture_data(path: Path) -> bytes:
    """A JPEG's compressed picture, from its start-of-scan marker on."""
    data = path.read_bytes()
    return data[data.index(b"\xff\xda"):]


def wait_scan(s: Session) -> None:
    for _ in range(1200):
        if s.state != "scanning":
            return
        time.sleep(0.05)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        taken = time.mktime((2018, 8, 12, 9, 15, 0, 0, 0, -1))

        # The JPEG writer on its own: added losslessly, only where there's no EXIF.
        bare = tmp / "bare.jpg"
        photo(3).save(bare, quality=85)
        before = picture_data(bare)
        pixels = Image.open(bare).tobytes()
        check(core.add_date_taken(bare, taken), "a date taken can be added to a JPEG without EXIF")
        check(picture_data(bare) == before and Image.open(bare).tobytes() == pixels,
              "the picture data is byte for byte the same afterwards (nothing re-encoded)")
        check(abs((core.read_meta(bare).taken or 0) - taken) < 1, "the date taken reads back")

        has_exif = tmp / "has_exif.jpg"
        ex = Image.Exif()
        ex[271] = "Canon"
        photo(3).save(has_exif, quality=85, exif=ex)
        raw = has_exif.read_bytes()
        check(not core.add_date_taken(has_exif, taken) and has_exif.read_bytes() == raw,
              "a JPEG that already has EXIF is never rewritten")
        png = tmp / "pic.png"
        photo(3).save(png)
        check(not core.add_date_taken(png, taken), "non-JPEG files aren't written to")
        check(not list(tmp.glob("*cleansweep-tmp*")), "no temporary files are left behind")

        # Through a real merge.
        root = tmp / "library"
        old, new = root / "2018 holiday", root / "phone"
        old.mkdir(parents=True)
        new.mkdir()
        ex = Image.Exif()
        ex.get_ifd(0x8769)[36867] = time.strftime("%Y:%m:%d %H:%M:%S", time.localtime(taken))
        big = photo(9)
        big.save(new / "IMG_full.jpg", quality=95)                      # full size, but EXIF stripped (chat app)
        big.resize((800, 600)).save(old / "small_original.jpg", quality=80, exif=ex)  # smaller, kept its date
        os.utime(old / "small_original.jpg", (taken, taken + 60))
        a = photo(10)
        a.save(old / "same.jpg", quality=90)
        shutil.copy(old / "same.jpg", new / "same copy.jpg")
        os.utime(old / "same.jpg", (taken, taken))                      # identical copies, the older one moved later
        os.utime(new / "same copy.jpg", (taken + 86400, taken + 86400))

        s = Session()
        s.remover = lambda r, p: (core.move_to_trash(r, p), "moved")[1]  # not the real Recycle Bin in tests
        s.start_scan(root, False, True)
        wait_scan(s)
        sets = {s.group(i)["kind"]: i for i in range(len(s.groups))}
        sim = s.group(sets["similar"])
        keep = next(f for f in sim["files"] if f["name"] == "IMG_full.jpg")
        check(keep["suggested"], "the full-size copy without a date is the suggested keeper")
        before = (new / "IMG_full.jpg").read_bytes()
        r = s.merge(sets["similar"], keep["path"])
        check(any("no date taken" in line and "would add" in line for line in r["lines"]) and
              (new / "IMG_full.jpg").read_bytes() == before, "a dry run says it would add the date, and changes nothing")

        s.dry_run = False
        s.results.clear()
        r = s.merge(sets["similar"], keep["path"])
        kept = new / "IMG_full.jpg"
        check(abs((core.read_meta(kept).taken or 0) - taken) < 1, "merging gives the kept copy the other copy's date taken")
        check(abs(kept.stat().st_mtime - taken) < 2, "and its modified date becomes that date too")
        check(any("added date taken" in line for line in r["lines"]), f"the merge says so ({r['lines'][0]})")
        check(not (old / "small_original.jpg").exists(), "the other copy is removed")

        ex_i = sets["exact"]
        files = s.group(ex_i)["files"]
        kept_exact = next(f for f in files if f["suggested"])["path"]
        s.merge(ex_i, kept_exact)
        check(abs(Path(kept_exact).stat().st_mtime - taken) < 2,
              "identical copies: the kept file gets the earliest modified date of its copies")

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
