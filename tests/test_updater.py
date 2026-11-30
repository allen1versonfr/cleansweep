"""Updater checks against a fake GitHub release. Run: python tests/test_updater.py"""

import importlib
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_release import serve  # noqa: E402

failures = []


def check(cond: bool, what: str) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def fresh_updater(api_url: str, data_dir: Path):
    """The updater module pointed at a fake release, keeping its files in a temp folder."""
    os.environ["CLEANSWEEP_UPDATE_API"] = api_url
    os.environ["LOCALAPPDATA"] = str(data_dir)
    import updater
    return importlib.reload(updater)


def main() -> int:
    from version import VERSION
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        asset = tmp / "setup.bin"
        asset.write_bytes(os.urandom(300_000))

        u = fresh_updater(serve("9.9.9", asset) + "/latest", tmp / "data")
        check(u.newer("1.10.0", "1.9.9") and not u.newer("1.2.0", "1.2") and u.newer("v2", "1.99.99"),
              "versions compare as numbers, not text")
        v = u.check(log=lambda *_: None)
        check(v["available"] and v["latest"] == "9.9.9" and v["state"] == "idle", f"a newer release is found (running {VERSION})")
        check(v["notes"] == "What's new\n\n- Faster scans in 9.9.9", f"release notes are shown plain ({v['notes']!r})")
        check(not v["can_install"], "a copy run from source can't install updates itself")
        path = u.download(log=lambda *_: None)
        check(path.read_bytes() == asset.read_bytes() and path.name == "CleanSweep-Setup-9.9.9.exe",
              "the installer downloads in full under its version's name")
        try:
            u.launch_installer(path, log=lambda *_: None)
            check(False, "launching refuses on a copy that wasn't installed")
        except RuntimeError:
            check(True, "launching refuses on a copy that wasn't installed")

        u = fresh_updater(serve("9.9.9", asset, bad_digest=True) + "/latest", tmp / "data")
        u.check(log=lambda *_: None)
        try:
            u.download(log=lambda *_: None)
            check(False, "a download that doesn't match GitHub's checksum is rejected")
        except RuntimeError as e:
            leftovers = list((tmp / "data" / "CleanSweep" / "updates").glob("*9.9.9*"))
            check("checksum" in str(e) and not leftovers, "a download that doesn't match GitHub's checksum is rejected")

        u = fresh_updater(serve("0.0.1", asset) + "/latest", tmp / "data")
        v = u.check(log=lambda *_: None)
        check(not v["available"], "an older release is not offered")

        u = fresh_updater(serve("1.0.0", asset, tag="nightly") + "/latest", tmp / "data")
        v = u.check(log=lambda *_: None)
        check(v["state"] == "error" and not v["available"], "a release without a version number is skipped")

        u = fresh_updater("http://127.0.0.1:9/latest", tmp / "data")
        v = u.check(log=lambda *_: None)
        check(v["state"] == "error" and "internet" in v["error"], "no connection gives a plain message")

        u.set_auto(False)
        check(u.prefs() == {"auto": False}, "turning automatic checks off is remembered")

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
