"""The viewer's file server. Run: python tests/test_media.py"""

import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from mediaserver import MediaServer  # noqa: E402

failures = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def get(url: str, headers=None):
    """(status, headers, body); errors give their status."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=5) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, b""


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        jpg = tmp / "photo.jpg"
        Image.new("RGB", (64, 48), "teal").save(jpg)
        tif = tmp / "scan.tif"
        Image.new("RGB", (64, 48), "orange").save(tif)
        vid = tmp / "clip.mp4"
        vid.write_bytes(os.urandom(100_000))
        secret = tmp / "secret.txt"
        secret.write_text("not for the page")

        m = MediaServer()
        u = m.url(jpg)
        status, h, body = get(u)
        check(status == 200 and body == jpg.read_bytes() and h["Content-Type"] == "image/jpeg",
              "a registered photo is served as it is")
        check(u.startswith("http://127.0.0.1:"), "the server only listens on this PC")

        status, h, body = get(m.url(vid), {"Range": "bytes=1000-1999"})
        check(status == 206 and body == vid.read_bytes()[1000:2000] and h["Content-Range"] == "bytes 1000-1999/100000"
              and h["Content-Type"] == "video/mp4", "videos answer range requests, so they can be seeked")
        status, _, body = get(m.url(vid), {"Range": "bytes=-500"})
        check(status == 206 and body == vid.read_bytes()[-500:], "a range from the end works too")

        status, h, body = get(m.url(tif))
        check(status == 200 and h["Content-Type"] == "image/jpeg" and body[:2] == b"\xff\xd8",
              "a TIFF is converted to JPEG for the window")

        base = u.rsplit("/", 3)[0]
        key, fid = u.split("/")[3], u.split("/")[4]
        check(get(f"{base}/wrongkey/{fid}/x")[0] == 404, "a wrong key is refused")
        check(get(f"{base}/{key}/nosuchfile/x")[0] == 404, "a file that wasn't registered is refused")
        check(get(f"{base}/{key}/..%2f..%2fsecret.txt/x")[0] == 404, "paths can't be smuggled in")

        m.forget_all()
        check(get(u)[0] == 404, "after a new scan, earlier files are no longer served")
        m.stop()

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
