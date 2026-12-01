"""Removing copies: Recycle Bin, with a safe fallback. Run: python tests/test_recycle.py

The part that really uses the Recycle Bin only runs on GitHub's build machines (GITHUB_ACTIONS is set there), so
running the tests on your own PC never puts test files in your Recycle Bin."""

import glob
import os
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core  # noqa: E402
import recycle  # noqa: E402

failures = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "library"
        (root / "trip").mkdir(parents=True)

        check(recycle.can_recycle(root / "trip" / "x.jpg"), "files on a fixed local drive can go to the Recycle Bin")
        check(not recycle.can_recycle(Path(r"\\server\share\photos\x.jpg")),
              "network drives are never sent (Windows would delete for good)")

        # Fallback: no Recycle Bin on the drive, or Windows refuses -> kept in _duplicates, never deleted.
        real_can, real_send = recycle.can_recycle, recycle.send
        try:
            f = root / "trip" / "usb.jpg"
            f.write_bytes(b"on a USB stick")
            recycle.can_recycle = lambda p: False
            how = core.remove_copy(root, f)
            check(how == "moved" and (root / core.TRASH_NAME / "trip" / "usb.jpg").read_bytes() == b"on a USB stick"
                  and not f.exists(), "on a drive without a Recycle Bin, the copy is kept in _duplicates instead")

            g = root / "trip" / "refused.jpg"
            g.write_bytes(b"windows said no")
            recycle.can_recycle = lambda p: True
            recycle.send = lambda p: False
            how = core.remove_copy(root, g)
            check(how == "moved" and (root / core.TRASH_NAME / "trip" / "refused.jpg").exists(),
                  "if Windows can't recycle a file, it's kept in _duplicates, not lost")
        finally:
            recycle.can_recycle, recycle.send = real_can, real_send

        if not os.environ.get("GITHUB_ACTIONS"):
            print("skip the real Recycle Bin test (runs on GitHub only, so your Recycle Bin stays untouched)")
        else:
            marker = f"cleansweep recycle test {uuid.uuid4()}".encode()
            h = root / "trip" / f"recycle-me-{uuid.uuid4().hex[:8]}.jpg"
            h.write_bytes(marker)
            how = core.remove_copy(root, h)
            check(how == "recycled" and not h.exists(), "a copy is sent to the Recycle Bin and is gone from its folder")
            drive = os.path.splitdrive(str(h))[0]
            binned = [p for p in glob.glob(f"{drive}\\$Recycle.Bin\\*\\$R*") if os.path.getsize(p) == len(marker)]
            found = any(Path(p).read_bytes() == marker for p in binned)
            check(found, "and it really is in the Recycle Bin, where it can be restored")
            check(not (root / core.TRASH_NAME / "trip" / h.name).exists(), "it isn't also copied into _duplicates")

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
