"""Fingerprints remembered between scans. Run: python tests/test_cache.py"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import core  # noqa: E402
from cache import Cache  # noqa: E402
from make_media import build  # noqa: E402

failures = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def outcome(res):
    """Everything a scan decides, comparable between scans."""
    rel = lambda p: str(p.relative_to(res.root))  # noqa: E731
    return sorted((g.kind, tuple(sorted(rel(m[0]) for m in g.members)), rel(g.members[0][0]), g.detail, g.note)
                  for g in res.groups)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        root = build(tmp / "library")
        db = tmp / "cache.db"

        t = time.perf_counter()
        c = Cache(db)
        first = core.scan(root, cache=c)
        c.close()
        t1 = time.perf_counter() - t
        check(c.misses > 0 and c.hits == 0, f"first scan reads everything ({c.misses} values stored)")

        t = time.perf_counter()
        c = Cache(db)
        second = core.scan(root, cache=c)
        c.close()
        t2 = time.perf_counter() - t
        check(outcome(second) == outcome(first), "a scan from the cache finds exactly the same sets, keepers and notes")
        check(c.misses == 0 and c.hits > 0, f"nothing is read again when nothing changed ({c.hits} values reused)")
        check(t2 < t1, f"the repeat scan is faster ({t1:.1f}s, then {t2:.1f}s)")

        uncached = core.scan(root)
        check(outcome(uncached) == outcome(first), "scanning with or without a cache gives the same result")

        # A changed file is read again; the rest still come from the cache.
        changed = root / "2019 trip" / "beach (1).jpg"
        changed.write_bytes(changed.read_bytes() + b"\0")
        os.utime(changed, (time.time(), time.time() + 5))
        c = Cache(db)
        third = core.scan(root, cache=c)
        c.close()
        rel = lambda p: str(p.relative_to(root)).replace("\\", "/")  # noqa: E731
        beach = next((g for g in third.groups if g.kind == "exact" and "2019 trip/beach.jpg" in {rel(m[0]) for m in g.members}), None)
        check(beach is not None and "2019 trip/beach (1).jpg" not in {rel(m[0]) for m in beach.members},
              "a file changed since the last scan is read again (it's no longer an identical copy)")
        check(0 < c.misses < c.hits, f"only the changed file is read again ({c.misses} read, {c.hits} reused)")

        # Files that are gone are forgotten.
        changed.unlink()
        c = Cache(db)
        core.scan(root, cache=c)
        rows = c._db.execute("SELECT COUNT(*) FROM entries WHERE path=?", (str(changed),)).fetchone()[0]
        c.close()
        check(rows == 0, "a deleted file's entries are dropped")

        # A damaged cache file is replaced, not fatal.
        db.write_bytes(b"this is not a database" * 100)
        try:
            c = Cache(db)
            again = core.scan(root, cache=c)
            c.close()
            check(bool(again.groups), "a damaged cache file is started over")
        except Exception as e:
            check(False, f"a damaged cache file is started over ({e!r})")

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
