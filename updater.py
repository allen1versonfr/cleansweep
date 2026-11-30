"""Updates from GitHub Releases, the same way ClipRadar does it.

CleanSweep asks GitHub for the latest release and compares its tag (vX.Y.Z) with the running version. Installed
copies download the new CleanSweep-Setup.exe, check it against GitHub's checksum, and run it silently with /UPDATE=1:
the installer waits for CleanSweep to close, upgrades it in place and opens it again. Portable and source copies
point to the release page instead.

CLEANSWEEP_UPDATE_API overrides the release URL (tests).
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from version import VERSION

REPO = "allen1versonfr/cleansweep"
API = os.environ.get("CLEANSWEEP_UPDATE_API", f"https://api.github.com/repos/{REPO}/releases/latest")
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
SETUP_ASSET = "CleanSweep-Setup.exe"
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CleanSweep"
PREFS = DATA_DIR / "update.json"
DOWNLOADS = DATA_DIR / "updates"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent

_lock = threading.Lock()
state = {
    "current": VERSION,
    "state": "idle",          # idle | checking | downloading | installing | error
    "available": False,
    "latest": "",
    "notes": "",
    "page": RELEASES_PAGE,
    "size": 0,
    "progress": 0.0,
    "error": "",
    "checked": 0.0,
}
_asset: dict = {}


def parse_version(v: str) -> tuple:
    """'v1.10.2' -> (1, 10, 2). Anything after the numbers (-beta) is ignored."""
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def newer(a: str, b: str) -> bool:
    """True when version a is newer than version b."""
    pa, pb = parse_version(a), parse_version(b)
    n = max(len(pa), len(pb))
    return pa + (0,) * (n - len(pa)) > pb + (0,) * (n - len(pb))


def installed() -> bool:
    """Installed with Setup, so it can update itself: the uninstaller sits next to the exe."""
    return getattr(sys, "frozen", False) and sys.platform == "win32" and (APP_DIR / "unins000.exe").is_file()


def prefs() -> dict:
    try:
        return {"auto": bool(json.loads(PREFS.read_text("utf-8")).get("auto", True))}
    except (OSError, ValueError, AttributeError):
        return {"auto": True}


def set_auto(auto: bool) -> None:
    try:
        PREFS.parent.mkdir(parents=True, exist_ok=True)
        PREFS.write_text(json.dumps({"auto": bool(auto)}), "utf-8")
    except OSError:
        pass


def view() -> dict:
    with _lock:
        v = dict(state)
        has_asset = bool(_asset.get("browser_download_url"))
    v["can_install"] = installed() and has_asset
    v["auto"] = prefs()["auto"]
    return v


def _request(url: str, timeout: float = 15, accept: str = "application/vnd.github+json"):
    req = urllib.request.Request(url, headers={
        "Accept": accept, "User-Agent": f"CleanSweep/{VERSION}", "X-GitHub-Api-Version": "2022-11-28"})
    return urllib.request.urlopen(req, timeout=timeout)


def _plain_notes(md: str) -> str:
    """Release notes for display: drop the download footer and markdown emphasis."""
    md = (md or "").split("\n---", 1)[0]
    md = re.sub(r"\*\*(.+?)\*\*", r"\1", md)
    md = re.sub(r"`([^`]+)`", r"\1", md)
    md = re.sub(r"^#+\s*", "", md, flags=re.M)
    return md.strip()


def check(log=print) -> dict:
    """Ask GitHub for the latest release. Never raises; problems land in state['error']."""
    with _lock:
        if state["state"] in ("checking", "downloading", "installing"):
            return dict(state)
        state.update(state="checking", error="")
    try:
        with _request(API) as r:
            rel = json.load(r)
        tag = rel.get("tag_name") or ""
        if not parse_version(tag):
            raise ValueError(f"unexpected release tag {tag!r}")
        asset = next((a for a in rel.get("assets") or [] if a.get("name") == SETUP_ASSET), {})
        avail = newer(tag, VERSION)
        with _lock:
            _asset.clear()
            _asset.update(asset)
            state.update(state="idle", available=avail, latest=tag.lstrip("v"), notes=_plain_notes(rel.get("body", "")),
                         page=rel.get("html_url") or RELEASES_PAGE, size=int(asset.get("size") or 0),
                         checked=time.time(), error="")
        log(f"Update check: latest {tag}, running {VERSION}{' (update available)' if avail else ''}")
    except urllib.error.HTTPError as e:
        msg = ("GitHub is limiting update checks right now. Try again in an hour." if e.code in (403, 429)
               else f"Couldn't check for updates (GitHub said {e.code}).")
        with _lock:
            state.update(state="error", error=msg, checked=time.time())
    except ValueError as e:
        log(f"Update check: {e}")
        with _lock:
            state.update(state="error", available=False, checked=time.time(),
                         error="The latest release on GitHub doesn't have a version number, so it was skipped.")
    except Exception as e:
        log(f"Update check failed: {e}")
        with _lock:
            state.update(state="error", checked=time.time(),
                         error="Couldn't reach GitHub to check for updates. Check your internet connection.")
    return view()


def download(log=print) -> Path:
    """Download the new installer and check it against GitHub's checksum. Returns its path."""
    with _lock:
        if not state["available"] or not _asset.get("browser_download_url"):
            raise RuntimeError("There's no update to download.")
        url, size, digest = _asset["browser_download_url"], int(_asset.get("size") or 0), _asset.get("digest") or ""
        ver = state["latest"]
        state.update(state="downloading", progress=0.0, error="")
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    for old in DOWNLOADS.glob("CleanSweep-Setup-*"):  # earlier updates
        try:
            old.unlink()
        except OSError:
            pass
    dest = DOWNLOADS / f"CleanSweep-Setup-{ver}.exe"
    part = dest.with_suffix(".part")
    try:
        h = hashlib.sha256()
        got = 0
        with _request(url, timeout=60, accept="application/octet-stream") as r, open(part, "wb") as f:
            total = size or int(r.headers.get("Content-Length") or 0)
            while chunk := r.read(1 << 20):
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if total:
                    with _lock:
                        state["progress"] = min(got / total, 1.0)
        if size and got != size:
            raise RuntimeError(f"the download was incomplete ({got} of {size} bytes)")
        if digest.startswith("sha256:") and h.hexdigest() != digest.split(":", 1)[1].lower():
            raise RuntimeError("the download didn't match GitHub's checksum")
        os.replace(part, dest)
    except Exception as e:
        try:
            part.unlink()
        except OSError:
            pass
        log(f"Update download failed: {e}")
        msg = (f"Couldn't download the update: {e}" if isinstance(e, RuntimeError)
               else "Couldn't download the update. Check your internet connection and try again.")
        with _lock:
            state.update(state="error", error=msg)
        raise RuntimeError(msg) from None
    with _lock:
        state["progress"] = 1.0
    log(f"Update {ver} downloaded to {dest}")
    return dest


def launch_installer(path: Path, log=print) -> None:
    """Run Setup silently. It waits for CleanSweep to close, upgrades it, then opens it again."""
    if not installed():
        raise RuntimeError("This copy of CleanSweep wasn't installed with Setup, so it can't update itself.")
    args = [str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1",
            f"/LOG={DOWNLOADS / 'update-install.log'}"]
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: outlives CleanSweep
    subprocess.Popen(args, close_fds=True, creationflags=flags, cwd=str(DOWNLOADS))
    with _lock:
        state["state"] = "installing"
    log(f"Started the installer for {state['latest']}")


def start_background(log=print) -> None:
    """Check a few seconds after start-up while automatic checks are on."""
    def run():
        time.sleep(4)
        if prefs()["auto"]:
            check(log)
    threading.Thread(target=run, daemon=True, name="update-check").start()
