"""End-to-end checks of the scanner on a generated library. Run: python tests/test_core.py"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import core  # noqa: E402
from make_media import build  # noqa: E402

failures = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = build(Path(tmp) / "library")
        res = core.scan(root)
        rel = lambda p: str(p.relative_to(root)).replace("\\", "/")  # noqa: E731
        sets = {(g.kind, frozenset(rel(m[0]) for m in g.members)): g for g in res.groups}
        keeper = {k: rel(g.members[0][0]) for k, g in sets.items()}

        beach = ("exact", frozenset({"2019 trip/beach.jpg", "2019 trip/beach (1).jpg", "2024 backup/nested/IMG_0001.jpg",
                                     "beach_loose.jpg"}))
        check(beach in sets, "identical photos in the same and in different subfolders, and loose in the main folder, "
                             "form one set")
        check(keeper.get(beach) == "2019 trip/beach.jpg", "identical photos: the older subfolder's copy is kept")

        clip = ("exact", frozenset({"2019 trip/clip.mp4", "2024 backup/clip.mp4"}))
        check(keeper.get(clip) == "2019 trip/clip.mp4", "identical videos: the older subfolder's copy is kept")

        unicode_pair = ("exact", frozenset({"2019 trip/été copy.mp4", "2024 backup/été vidéo.mp4"}))
        check(unicode_pair in sets, "non-ASCII file names are handled")

        small = ("similar", frozenset({"2019 trip/beach.jpg", "2024 backup/beach_small.jpg"}))
        check(small in sets, "a resized, re-saved photo is a look-alike")
        check(keeper.get(small) == "2019 trip/beach.jpg", "look-alike photos: the full-size copy is suggested")

        sunset = next((g for (k, fs), g in sets.items() if k == "similar" and "2019 trip/sunset.jpg" in fs), None)
        got = {rel(m[0]) for m in sunset.members} if sunset else set()
        want = {"2019 trip/sunset.jpg"} | {f"2024 backup/sunset_{x}" for x in
                                           ("rotated.jpg", "selfie.jpg", "framed.jpg", "screenshot.png", "bright.jpg",
                                            "resaved.png")}
        check(got == want, f"rotated, mirrored, framed, screenshot, brightened and re-saved copies are one set "
                           f"(missing {sorted(want - got)}, extra {sorted(got - want)})")
        if sunset:
            for word in ("rotated", "mirrored", "borders", "brightness"):
                check(word in sunset.detail, f"photo set says how copies differ: {word} ({sunset.detail})")
            check("2019 trip/sunset.jpg" == rel(sunset.members[0][0]), "the original, not a framed copy, is suggested")

        harbour = ("similar", frozenset({"2019 trip/harbour.jpg", "2024 backup/harbour_crop.jpg",
                                         "2024 backup/harbour_square.jpg", "2024 backup/harbour_small.jpg",
                                         "2024 backup/harbour_detail.jpg", "2024 backup/harbour_tiny.jpg"}))
        got = next((fs for k, fs in sets if k == "similar" and "2019 trip/harbour.jpg" in fs), frozenset())
        check(harbour in sets, "cropped copies (middle, square, shrunk, 4% and 2% of the photo) join their original "
                               f"(missing {sorted(harbour[1] - got)}, extra {sorted(got - harbour[1])})")
        if harbour in sets:
            check("cropped" in sets[harbour].detail, f"photo set says the copies are cropped ({sets[harbour].detail})")
            check(keeper.get(harbour) == "2019 trip/harbour.jpg", "cropped copies: the whole picture is suggested")

        lake = ("similar", frozenset({"2019 trip/lake_a.jpg", "2024 backup/lake_b.jpg"}))
        check(lake in sets, "copies that each cut a different area (one also black and white) are one set")
        park = next((fs for k, fs in sets if "2019 trip/park.jpg" in fs), frozenset())
        check("2024 backup/park_marked.jpg" in park, "a smaller copy with a username watermark in the corner matches")
        check("2024 backup/park_sticker.jpg" not in park, "a sticker over the middle of the photo: no match")

        all_rel = {rel(m[0]) for g in res.groups for m in g.members}
        check(not {"2019 trip/pano_left.jpg", "2024 backup/pano_right.jpg"} & all_rel, "overlapping panorama halves: no match")
        check(not {"2019 trip/logo_1.jpg", "2024 backup/logo_2.jpg"} & all_rel, "different photos with the same logo: no match")
        check(not {"2019 trip/burst_1.jpg", "2024 backup/burst_2.jpg"} & all_rel, "burst shots of one scene: no match")
        check(not {"2019 trip/meme1.png", "2024 backup/meme2.png"} & all_rel, "same template, different caption: no match")
        check(not {"2019 trip/blank1.png", "2024 backup/blank2.png"} & all_rel, "blank images: no match")

        videos = ("similar", frozenset({"2019 trip/clip.mp4", "2024 backup/clip_small.mp4", "2024 backup/clip_letterbox.mp4",
                                        "2024 backup/clip_trim.mp4", "2024 backup/clip_mirror.mp4",
                                        "2024 backup/clip_sideways.mp4", "2024 backup/clip_upside.mp4"}))
        check(videos in sets, "re-encoded, smaller, letterboxed, trimmed, mirrored and rotated videos are one look-alike set")
        check(keeper.get(videos) == "2019 trip/clip.mp4", "look-alike videos: black bars don't make a copy look sharper")
        if videos in sets:
            d = sets[videos].detail
            check("trimmed" in d and "mirrored" in d and "rotated" in d, f"video set says how copies differ ({d})")
        street = ("similar", frozenset({"2019 trip/street.mp4", "2024 backup/street_zoom.mp4",
                                        "2024 backup/street_vertical.mp4"}))
        got = next((fs for k, fs in sets if k == "similar" and "2019 trip/street.mp4" in fs), frozenset())
        check(street in sets, f"cropped videos (zoomed, cut to vertical) join their original "
                              f"(missing {sorted(street[1] - got)}, extra {sorted(got - street[1])})")
        if street in sets:
            check("cropped" in sets[street].detail, f"video set says the copies are cropped ({sets[street].detail})")
            check(keeper.get(street) == "2019 trip/street.mp4", "cropped videos: the uncropped original is suggested")
        check("2024 backup/other_take.mp4" not in all_rel, "a different video against the same background: no match")

        m = res.meta[root / "2019 trip" / "beach.jpg"]
        check(m.camera == "Canon EOS 80D" and m.taken is not None and (m.width, m.height) == (1600, 1200),
              "photo metadata: camera, date taken, resolution")
        v = res.meta[root / "2019 trip" / "clip.mp4"]
        check(v.duration is not None and abs(v.duration - 6.0) < 0.2 and (v.width, v.height) == (320, 240),
              "video metadata: length and size from the MP4 header")
        trip, backup = res.ages[root / "2019 trip"], res.ages[root / "2024 backup"]
        check(trip < backup, "the subfolder holding the oldest photo counts as older")

        # Moving: only the files asked for, into _duplicates, keeping their paths.
        core.move_to_trash(root, root / "2024 backup" / "clip.mp4")
        check((root / core.TRASH_NAME / "2024 backup" / "clip.mp4").exists() and not (root / "2024 backup" / "clip.mp4").exists(),
              "a moved duplicate lands in _duplicates under its old path")
        again = core.scan(root)
        check(not any(core.TRASH_NAME in str(p) for p in again.owner), "_duplicates is never scanned")

        # The session the app's screens drive: dry run, skip, real merge.
        import time
        from session import Session
        s = Session()
        s.remover = lambda r, p: (core.move_to_trash(r, p), "moved")[1]  # not the real Recycle Bin in tests
        s.start_scan(root, False, True)
        for _ in range(600):
            if s.state != "scanning":
                break
            time.sleep(0.05)
        check(s.state == "done" and s.overview()["sets"], "session scan finishes with sets")
        first = s.group(0)
        keep = next(f for f in first["files"] if not f["suggested"])["path"]  # keep a non-suggested copy
        r = s.merge(0, keep)
        check(r["dry"] and r["moved"] == len(first["files"]) - 1 and all(Path(f["path"]).exists() for f in first["files"]),
              "dry-run merge reports moves but moves nothing")
        s.skip(1)
        check(s.summary()["skipped"] == 1 and s.overview()["sets"][1]["result"] == "skipped", "skipped sets are recorded")
        s.dry_run = False
        r = s.merge(0, keep)
        gone = [f["path"] for f in first["files"] if f["path"] != keep]
        check(not r["dry"] and Path(keep).exists() and not any(Path(p).exists() for p in gone),
              "real merge keeps the chosen copy and moves the rest")
        check(s.group(0)["files"] and len(s.group(0)["files"]) == 1 and not s.overview()["sets"][0]["live"],
              "a merged set is no longer open")

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
